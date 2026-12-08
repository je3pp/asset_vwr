"""TOML configuration loading and validation. See config.example.toml."""
from __future__ import annotations

import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Union

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised on 3.9/3.10
    import tomli as tomllib

from .models import ASSET_TYPES, DAILY, Asset, ProviderConfig
from .news import DEFAULT_NEWS_QUERY, DEFAULT_NEWS_URL, check_query_template
from .paths import default_cache_path, default_config_path


class ConfigError(Exception):
    pass


@dataclass
class UIConfig:
    detail_pane: str = "right"         # "right" (default) or "left"
    default_view: str = "table"        # "table" or "chart"
    default_scope: str = "1D"          # shared table/chart/list scope (D-014)
    default_sort: str = "config"       # asset list order: config | alpha | best | worst (D-017)
    realtime_interval: float = 10.0    # seconds between cache re-reads in real-time mode
    news_url: str = DEFAULT_NEWS_URL       # 'n' search URL, must contain {query} (D-024)
    news_query: str = DEFAULT_NEWS_QUERY   # 'n' search text: {name} {symbol} {provider_symbol} {type}


@dataclass
class Config:
    path: Optional[Path]
    cache_path: Path
    providers: Dict[str, ProviderConfig]
    assets: List[Asset]
    ui: UIConfig = field(default_factory=UIConfig)

    def assets_for(self, provider: str) -> List[Asset]:
        return [a for a in self.assets if a.provider == provider]


def load_config(path: Union[str, Path, None] = None) -> Config:
    p = Path(path).expanduser() if path else default_config_path()
    if not p.exists():
        raise ConfigError(
            f"config file not found: {p}\n"
            f"copy config.example.toml there (see README, 'Configure')."
        )
    try:
        with open(p, "rb") as fh:
            data = tomllib.load(fh)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"{p}: invalid TOML: {exc}") from exc
    return parse_config(data, p)


def parse_config(data: Dict[str, Any], path: Optional[Path] = None) -> Config:
    general = data.get("general", {})
    cache_path = Path(general["cache_path"]).expanduser() if general.get("cache_path") else default_cache_path()

    providers: Dict[str, ProviderConfig] = {}
    for name, pdata in (data.get("providers") or {}).items():
        if not isinstance(pdata, dict):
            raise ConfigError(f"[providers.{name}] must be a table")
        ptype = str(pdata.get("type", name))
        # csv files have daily bars only (D-030), so it needs no 'intervals' line
        intervals = list(pdata.get("intervals", [DAILY] if ptype == "csv" else [DAILY, "5m"]))
        if DAILY not in intervals:
            raise ConfigError(f"[providers.{name}] intervals must include '{DAILY}'")
        providers[name] = ProviderConfig(
            name=name,
            type=ptype,
            enabled=bool(pdata.get("enabled", True)),
            intervals=intervals,
            options=dict(pdata.get("options", {})),
        )
    if not providers:
        raise ConfigError("no [providers.<name>] section configured")

    assets: List[Asset] = []
    seen = set()
    for i, a in enumerate(data.get("assets") or []):
        if "symbol" not in a:
            raise ConfigError(f"[[assets]] entry #{i + 1} has no 'symbol'")
        prov = a.get("provider") or next(iter(providers))
        if prov not in providers:
            raise ConfigError(f"asset {a['symbol']}: unknown provider '{prov}'")
        atype = a.get("type", "stock")
        if atype not in ASSET_TYPES:
            raise ConfigError(f"asset {a['symbol']}: type must be one of {ASSET_TYPES}")
        decimals = a.get("decimals")
        if decimals is not None and (isinstance(decimals, bool) or not isinstance(decimals, int)
                                     or not 0 <= decimals <= 10):
            raise ConfigError(f"asset {a['symbol']}: decimals must be an integer 0..10")
        key = (prov, a["symbol"])
        if key in seen:
            raise ConfigError(f"asset {a['symbol']} configured twice for provider {prov}")
        seen.add(key)
        assets.append(
            Asset(
                symbol=a["symbol"],
                provider=prov,
                type=atype,
                name=a.get("name", ""),
                provider_symbol=a.get("provider_symbol", ""),
                currency=a.get("currency", ""),
                decimals=decimals,
            )
        )

    u = data.get("ui", {})
    ui = UIConfig(
        detail_pane=u.get("detail_pane", "right"),
        default_view=u.get("default_view", "table"),
        # default_period / default_horizon: accepted for configs written for 0.1.0
        default_scope=str(u.get("default_scope") or u.get("default_period")
                          or u.get("default_horizon") or "1D"),
        default_sort=str(u.get("default_sort", "config")),
        realtime_interval=float(u.get("realtime_interval", 10)),
        news_url=str(u.get("news_url", UIConfig.news_url)),
        news_query=str(u.get("news_query", UIConfig.news_query)),
    )
    if ui.detail_pane not in ("left", "right"):
        raise ConfigError("[ui] detail_pane must be 'left' or 'right'")
    if ui.default_view not in ("table", "chart"):
        raise ConfigError("[ui] default_view must be 'table' or 'chart'")
    from .analytics import SCOPE_KEYS, SORT_MODES   # local import: analytics imports cache, not config
    if ui.default_scope not in SCOPE_KEYS:
        raise ConfigError(f"[ui] default_scope must be one of {', '.join(SCOPE_KEYS)}")
    if ui.default_sort not in SORT_MODES:
        raise ConfigError(f"[ui] default_sort must be one of {', '.join(SORT_MODES)}")
    if "{query}" not in ui.news_url:
        raise ConfigError("[ui] news_url must contain {query}")
    if not ui.news_url.startswith(("https://", "http://")):
        raise ConfigError("[ui] news_url must start with https:// or http://")
    err = check_query_template(ui.news_query)
    if err:
        raise ConfigError(f"[ui] news_query: {err}")
    if ui.realtime_interval < 1:
        raise ConfigError("[ui] realtime_interval must be >= 1 second")

    return Config(path=path, cache_path=cache_path, providers=providers, assets=assets, ui=ui)
