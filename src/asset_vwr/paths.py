"""XDG-style default locations. See docs/DECISIONS.md D-010."""
from __future__ import annotations

import os
from pathlib import Path

APP = "asset_vwr"


def config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / APP


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(base) / APP


def default_config_path() -> Path:
    env = os.environ.get("ASSET_VWR_CONFIG")
    return Path(env).expanduser() if env else config_dir() / "config.toml"


def default_cache_path() -> Path:
    return cache_dir() / "cache.sqlite"


def csv_file_path(options: dict, symbol: str, remote_symbol: str) -> Path:
    """File of one asset of the ``csv`` provider (D-030).

    ``<dir>/<provider_symbol or symbol>.csv``, or ``files = { SYMBOL = "name.csv" }``
    (relative to ``dir``, or absolute). Shared by the provider and the edit screen's
    file check (D-047), which must not import ``asset_vwr.providers`` (D-003).
    """
    base = Path(os.path.expandvars(str(options.get("dir", "")))).expanduser()
    files = {str(k): str(v) for k, v in dict(options.get("files", {})).items()}
    name = files.get(symbol) or f"{remote_symbol}.csv"
    p = Path(os.path.expandvars(name)).expanduser()
    return p if p.is_absolute() else base / p
