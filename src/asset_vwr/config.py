"""TOML configuration loading and validation. See config.example.toml."""
from __future__ import annotations

import os
import shlex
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
from .portfolio import DEFAULT_BASE_CURRENCY, fx_pair


class ConfigError(Exception):
    pass


LIST_LABELS = ("symbol", "name")      # [ui] list_label (D-054)


@dataclass
class UIConfig:
    detail_pane: str = "right"         # "right" (default) or "left"
    default_view: str = "table"        # "table" or "chart"
    default_scope: str = "1D"          # shared table/chart/list scope (D-014)
    default_sort: str = "config"       # asset list order: config | alpha | best | worst | value (D-017, D-035)
    realtime_interval: float = 10.0    # seconds between cache re-reads in real-time mode
    news_url: str = DEFAULT_NEWS_URL       # 'n' search URL, must contain {query} (D-024)
    news_query: str = DEFAULT_NEWS_QUERY   # 'n' search text: {name} {symbol} {provider_symbol} {type}
    list_width: Optional[int] = None   # fixed left pane width; None = sized at startup (D-036)
    start_private: bool = False        # start with holdings / values masked ('p', D-037)
    list_label: str = "symbol"         # left list column: "symbol" or "name" ('l' toggles, D-054)
    name_width: int = 16               # max characters of a name in the list (D-054)
    theme: str = "textual-dark"        # Textual theme; a pick in the palette is saved here (D-055)


@dataclass
class Config:
    path: Optional[Path]
    cache_path: Path
    providers: Dict[str, ProviderConfig]
    assets: List[Asset]
    ui: UIConfig = field(default_factory=UIConfig)
    base_currency: str = DEFAULT_BASE_CURRENCY   # values and the total are shown in it (D-033)
    collector_cmd: Optional[List[str]] = None    # 'f' / 'F' run this collector (D-046)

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
    base_currency = general.get("base_currency", DEFAULT_BASE_CURRENCY)
    if not (isinstance(base_currency, str) and len(base_currency) == 3 and base_currency.isalpha()):
        raise ConfigError("[general] base_currency must be a 3-letter currency code, e.g. \"EUR\"")
    base_currency = base_currency.upper()
    collector_cmd = parse_collector_cmd(general.get("collector_cmd"))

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
        holdings = a.get("holdings")
        if holdings is not None:
            if isinstance(holdings, bool) or not isinstance(holdings, (int, float)) or holdings < 0:
                raise ConfigError(f"asset {a['symbol']}: holdings must be a number >= 0")
            holdings = float(holdings)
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
                holdings=holdings,
            )
        )
        if atype == "fx" and holdings is not None and fx_pair(assets[-1]) is None:
            raise ConfigError(f"asset {a['symbol']}: fx holdings need a symbol or provider_symbol "
                              f"like EURCHF or EURCHF=X (base currency first)")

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
        list_width=u.get("list_width"),
        start_private=u.get("start_private", False),
        list_label=u.get("list_label", "symbol"),
        name_width=u.get("name_width", 16),
        theme=u.get("theme", UIConfig.theme),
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
    lw = ui.list_width
    if lw is not None and (isinstance(lw, bool) or not isinstance(lw, int) or not 24 <= lw <= 200):
        raise ConfigError("[ui] list_width must be an integer 24..200")
    if not isinstance(ui.start_private, bool):
        raise ConfigError("[ui] start_private must be true or false")
    if ui.list_label not in LIST_LABELS:
        raise ConfigError("[ui] list_label must be 'symbol' or 'name'")
    nw = ui.name_width
    if isinstance(nw, bool) or not isinstance(nw, int) or not 8 <= nw <= 40:
        raise ConfigError("[ui] name_width must be an integer 8..40")
    # the name is checked by the viewer against Textual's themes (config must not import Textual)
    if not isinstance(ui.theme, str) or not ui.theme.strip():
        raise ConfigError("[ui] theme must be a theme name, e.g. \"textual-dark\"")

    return Config(path=path, cache_path=cache_path, providers=providers, assets=assets, ui=ui,
                  base_currency=base_currency, collector_cmd=collector_cmd)


def parse_collector_cmd(value: Any) -> Optional[List[str]]:
    """``[general] collector_cmd``: a list of strings, or one string split like a shell
    would (on Windows without treating backslashes as escapes). None = find it (D-046)."""
    if value is None:
        return None
    if isinstance(value, str):
        try:
            cmd = shlex.split(value, posix=os.name != "nt")
        except ValueError as exc:
            raise ConfigError(f"[general] collector_cmd: {exc}") from exc
        if os.name == "nt":
            cmd = [c[1:-1] if len(c) > 1 and c[0] == c[-1] == '"' else c for c in cmd]
    elif isinstance(value, list) and all(isinstance(c, str) for c in value):
        cmd = list(value)
    else:
        raise ConfigError("[general] collector_cmd must be a string or a list of strings")
    if not cmd or not cmd[0].strip():
        raise ConfigError("[general] collector_cmd must not be empty")
    return [os.path.expanduser(cmd[0])] + cmd[1:]
