"""``asset_vwr`` command: start the viewer, or create an initial config."""
from __future__ import annotations

import argparse
import pkgutil
import sys
from pathlib import Path
from typing import List, Optional

from . import __version__
from .config import ConfigError, load_config
from .paths import default_cache_path, default_config_path


def example_config() -> str:
    data = pkgutil.get_data("asset_vwr", "config.example.toml")   # zip-safe (works in .pyz)
    assert data is not None
    return data.decode("utf-8")


def show_paths(config: Optional[str]) -> int:
    cfg_path = Path(config).expanduser() if config else default_config_path()
    cache_path = default_cache_path()
    note = ""
    if cfg_path.exists():
        try:
            cache_path = load_config(cfg_path).cache_path
        except ConfigError as exc:
            note = f"  (config invalid: {str(exc).splitlines()[0]})"
    for label, p in (("config", cfg_path), ("cache", cache_path),
                     ("lock", cache_path.with_suffix(".lock"))):
        state = "exists" if p.exists() else "missing"
        print(f"{label:<7}{p}  [{state}]")
    if note:
        print(note, file=sys.stderr)
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="asset_vwr",
        description="Terminal asset watcher (reads the cache filled by asset_vwr-collect).",
    )
    ap.add_argument("-c", "--config", help="config file (default: ~/.config/asset_vwr/config.toml)")
    ap.add_argument("--init", action="store_true",
                    help="write the example config to the config path (won't overwrite) and exit")
    ap.add_argument("--print-config", action="store_true", help="print the example config and exit")
    ap.add_argument("--paths", action="store_true",
                    help="show config, cache and lock file locations and exit")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    if args.print_config:
        sys.stdout.write(example_config())
        return 0
    if args.init:
        target = Path(args.config).expanduser() if args.config else default_config_path()
        if target.exists():
            print(f"{target} already exists; not overwriting", file=sys.stderr)
            return 1
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(example_config(), encoding="utf-8")
        print(f"wrote {target}")
        return 0

    if args.paths:
        return show_paths(args.config)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        print(f"asset_vwr: {exc}", file=sys.stderr)
        return 2

    from .ui.app import AssetVwrApp   # import Textual only when actually starting the UI

    AssetVwrApp(cfg).run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
