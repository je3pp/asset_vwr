"""Pure functions that turn cached bars into table rows and chart series.

Kept free of UI code so it can be unit-tested (and reused by a future
non-interactive output mode).
"""
from __future__ import annotations

import calendar
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .cache import Cache
from .models import DAILY, Asset, Bar, ProviderConfig
from .portfolio import Value, value_sort_key

DAY = 86400

# One shared scope for the left list, the table and the chart (D-014).
# +/- step through SCOPES (narrow -> wide). label -> (days back, intraday chart?)
# "YTD" starts at Jan 1 (UTC); "MAX" has no start. Intraday scopes mean
# "last N sessions" for stocks/ETFs (no overnight gaps) and a rolling N*24h
# window for crypto.
SCOPES = {
    "1D": (1, True),
    "5D": (5, True),
    "1M": (30, False),
    "YTD": (None, False),
    "6M": (182, False),
    "1Y": (365, False),
    "5Y": (1826, False),
    "MAX": (None, False),
}
SCOPE_KEYS = list(SCOPES)

# Sort modes of the left asset list, cycled with 's' (D-017).
# config = order of [[assets]] in the config file; alpha = by symbol (case-insensitive);
# best / worst = by Chg % of the current scope. Assets without data go last.
# value = by value in the base currency, largest first (D-035): then assets whose value
# cannot be converted, then assets without holdings.
SORT_MODES = ("config", "alpha", "best", "worst", "value")
SORT_LABELS = {"config": "", "alpha": "A-Z", "best": "best", "worst": "worst",
               "value": "value/share"}   # share = value / total: same order (D-039)


@dataclass
class Stats:
    price: Optional[float] = None
    ref: Optional[float] = None         # reference price at period start
    change: Optional[float] = None
    change_pct: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    volume: Optional[float] = None
    updated: Optional[int] = None       # UTC epoch of newest data point
    currency: str = ""
    name: str = ""
    exchange: str = ""                  # from the cached quote, for the detail block (D-041)


def sort_indices(assets: Sequence[Asset], stats: Dict[int, "Stats"], indices: Iterable[int],
                 mode: str, values: Optional[Dict[int, Optional["Value"]]] = None,
                 labels: Optional[Dict[int, str]] = None) -> List[int]:
    """Order asset indices (into ``assets``) for the list. Ties keep config order.

    ``values`` (index -> portfolio.Value or None) is needed for mode "value".
    ``labels`` (index -> text shown in the list): "alpha" sorts by it, so by name when
    the list shows names (D-054); default is the symbol.
    """
    idx = list(indices)
    if mode == "value":
        vals = values or {}
        return sorted(idx, key=lambda i: value_sort_key(vals.get(i), i))
    if mode == "alpha":
        lab = labels or {}
        return sorted(idx, key=lambda i: (lab.get(i, assets[i].symbol).lower(), i))
    if mode in ("best", "worst"):
        sign = -1.0 if mode == "best" else 1.0

        def key(i: int) -> Tuple[bool, float, int]:
            st = stats.get(i)
            v = st.change_pct if st else None
            return (v is None, sign * v if v is not None else 0.0, i)

        return sorted(idx, key=key)
    return sorted(idx)


def _ytd_start(now: Optional[float] = None) -> int:
    y = datetime.fromtimestamp(int(now if now is not None else time.time()), timezone.utc).year
    return calendar.timegm((y, 1, 1, 0, 0, 0))


def scope_start(scope: str, now: Optional[float] = None) -> Optional[int]:
    """Calendar start of a daily-based scope (None for MAX). Not used for 1D/5D."""
    if scope == "YTD":
        return _ytd_start(now)
    days = SCOPES[scope][0]
    if days is None:
        return None
    return int(now if now is not None else time.time()) - days * DAY


def compute_stats(cache: Cache, asset: Asset, pcfg: Optional[ProviderConfig], scope: str,
                  now: Optional[float] = None) -> Stats:
    prov = asset.provider
    st = Stats(name=asset.name, currency=asset.currency)
    q = cache.quote(prov, asset.symbol)
    if q:
        st.name = st.name or q.name
        st.currency = st.currency or q.currency
        st.exchange = q.exchange or ""

    daily_last = cache.latest_bar(prov, asset.symbol, DAILY)
    intraday = pcfg.intraday_interval if pcfg else None
    intra_last = cache.latest_bar(prov, asset.symbol, intraday) if intraday else None

    # current price: freshest of quote / intraday / daily
    candidates: List[Tuple[int, float]] = []
    if q and q.price is not None and q.market_time:
        candidates.append((q.market_time, q.price))
    if intra_last:
        candidates.append((intra_last.ts, intra_last.close))
    if daily_last:
        candidates.append((daily_last.ts, daily_last.close))
    if not candidates:
        return st
    st.updated, st.price = max(candidates, key=lambda c: c[0])

    if daily_last is None:
        return st

    if scope == "1D":
        prev = cache.bar_before(prov, asset.symbol, DAILY, daily_last.ts)
        st.ref = prev.close if prev else daily_last.open
        window = [daily_last]
    else:
        if scope == "5D":   # last 5 daily bars (sessions), like the chart
            recent = cache.bars(prov, asset.symbol, DAILY, since=daily_last.ts - 15 * DAY)
            window = recent[-5:]
            start = window[0].ts
        else:
            start = scope_start(scope, now)
            window = cache.bars(prov, asset.symbol, DAILY, since=start)
        before = cache.bar_before(prov, asset.symbol, DAILY, start) if start is not None else None
        if before:
            st.ref = before.close
        elif window:
            st.ref = window[0].open if window[0].open is not None else window[0].close
    highs = [b.high for b in window if b.high is not None]
    lows = [b.low for b in window if b.low is not None]
    vols = [b.volume for b in window if b.volume is not None]
    st.high = max(highs) if highs else None
    st.low = min(lows) if lows else None
    st.volume = sum(vols) if vols else None

    if st.price is not None and st.high is not None:
        st.high = max(st.high, st.price)
    if st.price is not None and st.low is not None:
        st.low = min(st.low, st.price)
    if st.ref:
        st.change = st.price - st.ref
        st.change_pct = st.change / st.ref * 100.0
    return st


def chart_series(cache: Cache, asset: Asset, pcfg: Optional[ProviderConfig],
                 scope: str, now: Optional[float] = None) -> Tuple[List[Bar], str]:
    """Bars for the chart and the interval actually used (falls back to daily)."""
    days, want_intraday = SCOPES[scope]
    intervals = []
    if want_intraday and pcfg and pcfg.intraday_interval:
        intervals.append(pcfg.intraday_interval)
    intervals.append(DAILY)
    for iv in intervals:
        last = cache.latest_bar(asset.provider, asset.symbol, iv)
        if not last:
            continue
        if want_intraday and iv != DAILY and asset.type != "crypto":
            bars = _last_sessions(cache.bars(asset.provider, asset.symbol, iv,
                                             since=last.ts - (days + 10) * DAY), days)
        elif want_intraday:
            # crypto intraday, or daily fallback for 1D/5D: rolling window from the last bar
            n = days if iv != DAILY else days + 1
            bars = cache.bars(asset.provider, asset.symbol, iv, since=last.ts - n * DAY)
        else:
            bars = cache.bars(asset.provider, asset.symbol, iv, since=scope_start(scope, now))
        if len(bars) >= 2:
            return bars, iv
    return [], DAILY


def _last_sessions(bars: List[Bar], n: int) -> List[Bar]:
    dates = sorted({b.ts // DAY for b in bars})
    keep = set(dates[-n:])
    return [b for b in bars if b.ts // DAY in keep]


# ------------------------------------------------------------------ format
def fmt_num(v: Optional[float], digits: Optional[int] = None) -> str:
    if v is None:
        return "-"
    if digits is None:
        a = abs(v)
        digits = 2 if a >= 1 else 4 if a >= 0.01 else 8
    return f"{v:,.{digits}f}"


FX_DECIMALS = 4   # D-022


def price_digits(asset: Optional[Asset]) -> Optional[int]:
    """Decimals for prices of ``asset``: the config override, 4 for fx, else automatic."""
    if asset is None:
        return None
    if asset.decimals is not None:
        return asset.decimals
    return FX_DECIMALS if asset.type == "fx" else None


def has_volume(asset: Optional[Asset]) -> bool:
    """FX has no meaningful volume (Yahoo reports 0); show "-" instead (D-022)."""
    return not (asset and asset.type == "fx")


def fmt_pct(v: Optional[float]) -> str:
    return "-" if v is None else f"{v:+.2f}%"


def fmt_volume(v: Optional[float]) -> str:
    if v is None:
        return "-"
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(v) >= div:
            return f"{v / div:.2f}{unit}"
    return f"{v:.0f}"


def fmt_age(ts: Optional[int], now: Optional[float] = None) -> str:
    if ts is None:
        return "-"
    s = int((now if now is not None else time.time()) - ts)
    if s < 0:
        s = 0
    if s < 90:
        return f"{s}s"
    if s < 5400:
        return f"{s // 60}m"
    if s < 2 * DAY:
        return f"{s // 3600}h"
    return f"{s // DAY}d"


def fmt_ts(ts: Optional[int], interval: str = "5m") -> str:
    if ts is None:
        return "-"
    if interval in (DAILY, "1wk"):
        return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")   # local time
