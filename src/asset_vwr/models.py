"""Plain data model shared by providers, cache, collector and UI.

This is the *only* contract a provider has to fulfil: return ``Bar`` lists and
optionally a ``Quote``. Keep it small. See docs/DECISIONS.md D-005.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

ASSET_TYPES = ("stock", "etf", "crypto", "fx")  # fx: currency pairs (D-022)
DAILY = "1d"


@dataclass(frozen=True)
class Asset:
    symbol: str                      # id used in the UI and cache
    provider: str                    # provider *instance* name from config
    type: str = "stock"              # one of ASSET_TYPES
    name: str = ""                   # display name (optional, provider may supply)
    provider_symbol: str = ""        # symbol as the provider knows it (default: symbol)
    currency: str = ""               # display currency override (optional)
    decimals: Optional[int] = None   # price decimals override (default: by type, D-022)
    holdings: Optional[float] = None # units held; None = watch only, no value (D-032)

    @property
    def remote_symbol(self) -> str:
        return self.provider_symbol or self.symbol


@dataclass(frozen=True)
class Bar:
    """One OHLCV bar. ``ts`` is UTC epoch seconds.

    Daily bars (interval "1d") use 00:00 UTC of the trading date, so the date
    is stable regardless of exchange time zone (D-009).
    """

    symbol: str
    interval: str
    ts: int
    open: Optional[float]
    high: Optional[float]
    low: Optional[float]
    close: float
    volume: Optional[float] = None


@dataclass(frozen=True)
class Quote:
    """Latest known metadata for an asset. All fields except symbol optional."""

    symbol: str
    price: Optional[float] = None
    market_time: Optional[int] = None   # UTC epoch of the price
    currency: str = ""
    name: str = ""
    exchange: str = ""


@dataclass
class ProviderConfig:
    name: str                         # instance name, e.g. "yahoo"
    type: str                         # registry key or "module:Class"
    enabled: bool = True
    intervals: List[str] = field(default_factory=lambda: [DAILY, "5m"])
    options: Dict[str, Any] = field(default_factory=dict)

    @property
    def intraday_interval(self) -> Optional[str]:
        for iv in self.intervals:
            if iv != DAILY:
                return iv
        return None
