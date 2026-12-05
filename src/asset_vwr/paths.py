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
