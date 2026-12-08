"""News search for the selected asset ('n', D-024).

Pure helpers (query/URL building, browser detection) are kept free of UI code so
they can be unit-tested. The viewer still makes no network request itself; it only
asks the operating system to open a URL in the user's browser (D-003).
"""
from __future__ import annotations

import logging
import os
import shlex
import string
import subprocess
import sys
import webbrowser
from typing import Mapping, Optional
from urllib.parse import quote_plus

from .models import Asset

log = logging.getLogger("asset_vwr.news")

# WSL without $BROWSER: hand the URL to the Windows default browser (D-028).
# Not explorer.exe: it opens File Explorer instead when the URL has a query string.
WSL_OPENER = ("rundll32.exe", "url.dll,FileProtocolHandler")

DEFAULT_NEWS_URL = "https://www.google.com/search?q={query}"
DEFAULT_NEWS_QUERY = "{name} {symbol} news current price"
QUERY_FIELDS = ("name", "symbol", "provider_symbol", "type")


def check_query_template(template: str) -> Optional[str]:
    """Return an error message if ``template`` uses unknown or malformed placeholders."""
    try:
        fields = [f for _, f, _, _ in string.Formatter().parse(template) if f is not None]
    except ValueError as exc:
        return f"malformed placeholder ({exc})"
    for f in fields:
        if f not in QUERY_FIELDS:
            return (f"unknown placeholder '{{{f}}}' (allowed: "
                    + ", ".join("{" + k + "}" for k in QUERY_FIELDS) + ")")
    return None


def build_query(asset: Asset, name: str = "", template: str = DEFAULT_NEWS_QUERY) -> str:
    """Search text for ``asset``. ``name`` is the display name (config, else provider).

    An empty name, or a name equal to the symbol, is left out (no duplicates);
    repeated whitespace is collapsed.
    """
    name = (name or "").strip()
    if name.lower() in (asset.symbol.lower(), asset.remote_symbol.lower()):
        name = ""
    text = template.format(name=name, symbol=asset.symbol,
                           provider_symbol=asset.remote_symbol, type=asset.type)
    return " ".join(text.split())


def build_url(query: str, url_template: str = DEFAULT_NEWS_URL) -> str:
    """Insert the URL-encoded query. ``str.replace`` so other braces in the URL are kept."""
    return url_template.replace("{query}", quote_plus(query))


def is_wsl(env: Optional[Mapping[str, str]] = None, platform: Optional[str] = None) -> bool:
    """Running inside WSL? (Linux with $WSL_DISTRO_NAME, set by WSL in every shell.)"""
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    return platform.startswith("linux") and bool(env.get("WSL_DISTRO_NAME"))


def _has_display(env: Mapping[str, str]) -> bool:
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))


def has_desktop(env: Optional[Mapping[str, str]] = None, platform: Optional[str] = None) -> bool:
    """Can a browser be opened without taking over the terminal?

    Windows, macOS and WSL (the Windows browser, D-028): always. Other Linux / Unix:
    only with a graphical session ($DISPLAY or $WAYLAND_DISPLAY) or an explicit
    $BROWSER. Without these, Python's webbrowser would fall back to console browsers
    (lynx, w3m), which would draw over the TUI.
    """
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if platform.startswith("win") or platform == "darwin" or is_wsl(env, platform):
        return True
    return bool(_has_display(env) or env.get("BROWSER"))


def needs_suspend(env: Optional[Mapping[str, str]] = None,
                  platform: Optional[str] = None) -> bool:
    """True when $BROWSER is run by ``run_browser_env`` with the TUI suspended.

    Linux/Unix with $BROWSER set and either no graphical session (it may be a console
    browser such as lynx or w3m, which needs the terminal) or WSL ($WSL_DISTRO_NAME;
    ``explorer.exe`` exits with code 1 even on success, which ``webbrowser`` would
    report as a failure).
    """
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if platform.startswith("win") or platform == "darwin" or not env.get("BROWSER"):
        return False
    return not _has_display(env) or is_wsl(env, platform)


def run_browser_env(url: str, env: Optional[Mapping[str, str]] = None) -> bool:
    """Run the first working $BROWSER entry (``os.pathsep``-separated, like webbrowser)
    with ``url``; ``%s`` in an entry is replaced, else the URL is appended. Arguments
    are allowed (``powershell.exe -c start``). Blocks until the command exits (the
    caller suspends the TUI). Success = the command could be started; its exit code is
    ignored (``explorer.exe`` returns 1 even when it opened the URL).
    """
    env = os.environ if env is None else env
    for entry in (env.get("BROWSER") or "").split(os.pathsep):
        if not entry.strip():
            continue
        try:
            args = shlex.split(entry)
        except ValueError:
            continue
        if "%s" in entry:
            args = [a.replace("%s", url) for a in args]
        else:
            args.append(url)
        log.debug("news: running $BROWSER entry %r", args)
        try:
            subprocess.call(args)
            return True
        except OSError as exc:
            log.debug("news: cannot run %r: %s", args, exc)
            continue
    return False


def run_wsl_opener(url: str) -> bool:
    """WSL: open ``url`` in the Windows default browser via ``rundll32.exe`` (D-028).

    ``url.dll,FileProtocolHandler`` passes the URL unchanged to the registered http(s)
    handler. No shell is involved, so no quoting issues. Output is discarded so nothing
    draws over the TUI; the exit code is ignored. False if rundll32.exe cannot be
    started (e.g. WSL interop disabled).
    """
    args = list(WSL_OPENER) + [url]
    log.debug("news: running %r", args)
    try:
        subprocess.call(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL)
        return True
    except OSError as exc:
        log.debug("news: cannot run %s: %s", WSL_OPENER[0], exc)
        return False


def open_in_browser(url: str) -> bool:
    """Open ``url`` in the default browser. False if no browser could be started."""
    log.debug("news: webbrowser.open(%r)", url)
    try:
        return bool(webbrowser.open(url, new=2))
    except Exception:   # webbrowser.Error, OSError from a broken $BROWSER, ...
        return False


def open_default(url: str, env: Optional[Mapping[str, str]] = None,
                 platform: Optional[str] = None) -> bool:
    """Open ``url`` when $BROWSER is not handled by ``run_browser_env``.

    WSL: ``rundll32.exe`` first (D-028); if that cannot be started, Python's
    ``webbrowser`` only with a graphical session (WSLg), else False (pop-up), because
    without one ``webbrowser`` may start a console browser over the TUI.
    Elsewhere: ``webbrowser``.
    """
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if is_wsl(env, platform):
        if run_wsl_opener(url):
            return True
        if not _has_display(env):
            return False
    return open_in_browser(url)
