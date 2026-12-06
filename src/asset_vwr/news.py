"""News search for the selected asset ('n', D-024).

Pure helpers (query/URL building, browser detection) are kept free of UI code so
they can be unit-tested. The viewer still makes no network request itself; it only
asks the operating system to open a URL in the user's browser (D-003).
"""
from __future__ import annotations

import os
import shlex
import string
import subprocess
import sys
import webbrowser
from typing import Mapping, Optional
from urllib.parse import quote_plus

from .models import Asset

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


def has_desktop(env: Optional[Mapping[str, str]] = None, platform: Optional[str] = None) -> bool:
    """Can a browser be opened without taking over the terminal?

    Windows and macOS: always. Linux / other Unix (incl. WSL): only with a graphical
    session ($DISPLAY or $WAYLAND_DISPLAY) or an explicit $BROWSER. Without these,
    Python's webbrowser would fall back to console browsers (lynx, w3m), which would
    draw over the TUI.
    """
    env = os.environ if env is None else env
    platform = sys.platform if platform is None else platform
    if platform.startswith("win") or platform == "darwin":
        return True
    return bool(env.get("DISPLAY") or env.get("WAYLAND_DISPLAY") or env.get("BROWSER"))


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
    no_display = not (env.get("DISPLAY") or env.get("WAYLAND_DISPLAY"))
    return no_display or bool(env.get("WSL_DISTRO_NAME"))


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
        try:
            subprocess.call(args)
            return True
        except OSError:
            continue
    return False


def open_in_browser(url: str) -> bool:
    """Open ``url`` in the default browser. False if no browser could be started."""
    try:
        return bool(webbrowser.open(url, new=2))
    except Exception:   # webbrowser.Error, OSError from a broken $BROWSER, ...
        return False
