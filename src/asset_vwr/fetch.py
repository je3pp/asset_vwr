"""Start the collector from the viewer: keys ``f`` / ``F`` (D-046).

The viewer still never fetches itself (D-003): it starts ``asset_vwr-collect`` as a
separate process, the same program cron runs, and shows its output. No Textual here;
``ui/fetchlog.py`` is the pop-up, ``ui/app.py`` starts the run.

Finding the collector (``find_collector``): ``[general] collector_cmd``, else
``asset_vwr-collect`` next to the running Python (the venv's ``bin/`` or ``Scripts\\``),
else on ``PATH``. None = not available (e.g. a viewer-only ``.pyz`` machine).
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Callable, List, Optional, Sequence

COLLECTOR = "asset_vwr-collect"
SKIPPED_TEXT = "another collector run is active"     # collector.py log line (lock held)


def find_collector(collector_cmd: Optional[Sequence[str]] = None,
                   executable: Optional[str] = None,
                   which: Callable[[str], Optional[str]] = shutil.which) -> Optional[List[str]]:
    """Command that starts the collector, or None if none is found (D-046)."""
    if collector_cmd:
        return list(collector_cmd)
    exe = executable if executable is not None else sys.executable
    if exe:
        here = Path(exe).parent
        for name in (COLLECTOR, COLLECTOR + ".exe"):
            p = here / name
            if p.is_file():
                return [str(p)]
    found = which(COLLECTOR)
    return [found] if found else None


def collector_args(base: Sequence[str], config_path: Optional[Path],
                   symbols: Optional[Sequence[str]] = None) -> List[str]:
    """``<collector> [-c CONFIG] -v [-a SYM ...]``; ``-v`` so every fetch is shown."""
    args = list(base)
    if config_path is not None:
        args += ["-c", str(config_path)]
    args.append("-v")
    for s in symbols or []:
        args += ["-a", s]
    return args


def result_text(returncode: Optional[int], lines: Sequence[str]) -> str:
    """One line for the end of the run, from the collector's exit codes (0 / 1 / 2)."""
    if returncode is None:
        return "could not start the collector"
    if returncode == 0:
        if any(SKIPPED_TEXT in ln for ln in lines):
            return "skipped: another collector run is active (cron?)"
        return "finished: ok"
    if returncode == 1:
        return "finished: at least one fetch failed (exit 1)"
    if returncode == 2:
        return "finished: config error (exit 2)"
    return f"finished: exit {returncode}"


class FetchRun:
    """One collector run: its command, output lines and exit code.

    ``listener`` (set by the pop-up while it is open) gets every new line; ``on_done``
    is called once at the end. Only one run at a time; the app keeps the last one so the
    pop-up can be reopened with its output.
    """

    def __init__(self, args: List[str], label: str):
        self.args = args
        self.label = label                     # "EBS.VI" or "all assets"
        self.lines: List[str] = []
        self.returncode: Optional[int] = None
        self.running = False
        self.started = 0.0
        self.ended = 0.0
        self.listener: Optional[Callable[[str], None]] = None
        self.proc: Optional[asyncio.subprocess.Process] = None

    @property
    def result(self) -> str:
        return "running …" if self.running else result_text(self.returncode, self.lines)

    @property
    def ok(self) -> bool:
        return self.returncode == 0

    def add(self, line: str) -> None:
        self.lines.append(line)
        if self.listener is not None:
            try:
                self.listener(line)
            except Exception:                  # a closing pop-up must not stop the run
                self.listener = None

    async def run(self) -> Optional[int]:
        """Start the process, stream stdout + stderr line by line, wait for the exit."""
        self.running = True
        self.started = time.time()
        env = dict(os.environ, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
        try:
            self.proc = await asyncio.create_subprocess_exec(
                *self.args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, env=env)
        except (OSError, ValueError) as exc:
            self.add(f"cannot start {self.args[0]}: {exc}")
            self.running = False
            self.ended = time.time()
            return None
        try:
            assert self.proc.stdout is not None
            while True:
                raw = await self.proc.stdout.readline()
                if not raw:
                    break
                self.add(raw.decode("utf-8", errors="replace").rstrip("\r\n"))
            self.returncode = await self.proc.wait()
        except asyncio.CancelledError:         # viewer quits during the run: stop it
            self.kill()
            raise
        finally:
            self.running = False
            self.ended = time.time()
        return self.returncode

    def kill(self) -> None:
        if self.proc is not None and self.proc.returncode is None:
            try:
                self.proc.kill()
            except ProcessLookupError:         # pragma: no cover - already gone
                pass
