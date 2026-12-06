"""Yahoo Finance provider via the ``yfinance`` library.

Notes (see docs/DECISIONS.md D-008):
* yfinance is unofficial and reads Yahoo's web endpoints; there is no SLA and
  its README restricts use to personal/research purposes.
* Intraday history is limited by Yahoo (e.g. 1m ~7 days, 5m ~60 days).
  ``start`` is clamped to those limits; longer intraday history only exists
  because the cache accumulates over time.
* Prices are split/dividend adjusted (``auto_adjust``, default True).
"""
from __future__ import annotations

import calendar
import time
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from ..models import DAILY, Asset, Bar, Quote
from ..paths import cache_dir
from .base import Provider, ProviderError

# Max look-back Yahoo serves per interval (days), with a small safety margin.
INTRADAY_LIMIT_DAYS = {
    "1m": 7, "2m": 59, "5m": 59, "15m": 59, "30m": 59,
    "60m": 729, "1h": 729, "90m": 59,
}
DEFAULT_BACKFILL_DAYS = {DAILY: 3650}


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
    except (TypeError, ValueError):
        return None
    return None if f != f else f   # NaN -> None


def _epoch(v: Any) -> Optional[int]:
    """UTC epoch seconds from an int/float or a tz-aware datetime / pandas Timestamp.

    yfinance 1.2 (last release for Python 3.9) returns ``regularMarketTime`` as int,
    yfinance >= 1.8 as a tz-aware pandas Timestamp (D-008).
    """
    if v is None or v == "":
        return None
    if hasattr(v, "timestamp"):
        try:
            return int(v.timestamp())
        except (TypeError, ValueError, OverflowError):
            return None
    try:
        return int(v)
    except (TypeError, ValueError, OverflowError):
        return None


class YahooProvider(Provider):
    supported_intervals = (DAILY, "1wk") + tuple(INTRADAY_LIMIT_DAYS)

    def __init__(self, name: str, options: Optional[Dict[str, Any]] = None):
        super().__init__(name, options)
        try:
            import yfinance as yf
        except ImportError as exc:  # pragma: no cover
            raise ProviderError(
                "yfinance is not installed; run: pip install 'asset_vwr[yahoo]'"
            ) from exc
        self.yf = yf
        # Keep yfinance's own small timezone cache next to ours.
        try:
            loc = cache_dir() / "yfinance"
            loc.mkdir(parents=True, exist_ok=True)
            yf.set_tz_cache_location(str(loc))
        except Exception:
            pass
        self.request_delay = float(self.options.get("request_delay", 0.5))
        self.auto_adjust = bool(self.options.get("auto_adjust", True))
        self.backfill_days: Dict[str, int] = dict(DEFAULT_BACKFILL_DAYS)
        self.backfill_days.update({k: int(v) for k, v in self.options.get("backfill_days", {}).items()})
        self._meta: Dict[str, Dict[str, Any]] = {}
        self._last_call = 0.0

    # ----------------------------------------------------------------- utils
    def _throttle(self) -> None:
        wait = self.request_delay - (time.monotonic() - self._last_call)
        if wait > 0:
            time.sleep(wait)
        self._last_call = time.monotonic()

    def _clamp_start(self, interval: str, start: Optional[datetime]) -> datetime:
        now = datetime.now(timezone.utc)
        limit = INTRADAY_LIMIT_DAYS.get(interval)
        default_days = self.backfill_days.get(interval, limit or 3650)
        earliest = now - timedelta(days=limit) if limit else None
        s = start or now - timedelta(days=default_days)
        if earliest and s < earliest:
            s = earliest
        return s

    # ------------------------------------------------------------- interface
    def fetch_bars(self, asset: Asset, interval: str, start: Optional[datetime]) -> List[Bar]:
        if interval not in self.supported_intervals:
            raise ProviderError(f"interval '{interval}' not supported by yahoo")
        s = self._clamp_start(interval, start)
        self._throttle()
        try:
            t = self.yf.Ticker(asset.remote_symbol)
            df = t.history(interval=interval, start=s, auto_adjust=self.auto_adjust,
                           raise_errors=True)
        except Exception as exc:  # yfinance raises many types incl. YFRateLimitError
            raise ProviderError(f"{type(exc).__name__}: {exc}") from exc
        try:
            meta = t.get_history_metadata() if hasattr(t, "get_history_metadata") else t.history_metadata
            if meta:
                self._meta[asset.symbol] = dict(meta)
        except Exception:
            pass
        return self.frame_to_bars(df, asset.symbol, interval, skip_weekend=asset.type == "fx")

    @staticmethod
    def frame_to_bars(df: Any, symbol: str, interval: str,
                      skip_weekend: bool = False) -> List[Bar]:
        """Convert a yfinance history DataFrame into Bars (also used by tests).

        ``skip_weekend`` (fx, D-022): drop daily bars dated Saturday/Sunday. Yahoo
        emits a flat weekend bar from a stale quote; real FX sessions start Sunday
        22:00 UTC and belong to Monday's daily bar. Intraday bars are kept.
        """
        bars: List[Bar] = []
        if df is None or len(df) == 0:
            return bars
        for idx, row in df.iterrows():
            close = _num(row.get("Close"))
            if close is None:
                continue
            if interval in (DAILY, "1wk"):
                d = idx.date()  # trading date in exchange time zone
                if skip_weekend and d.weekday() >= 5:
                    continue
                ts = calendar.timegm((d.year, d.month, d.day, 0, 0, 0))
            else:
                ts = int(idx.timestamp())
            bars.append(Bar(symbol, interval, ts, _num(row.get("Open")), _num(row.get("High")),
                            _num(row.get("Low")), close, _num(row.get("Volume"))))
        return bars

    def fetch_quote(self, asset: Asset) -> Optional[Quote]:
        m = self._meta.get(asset.symbol)
        if not m:
            return None
        return Quote(
            symbol=asset.symbol,
            price=_num(m.get("regularMarketPrice")),
            market_time=_epoch(m.get("regularMarketTime")),
            currency=str(m.get("currency") or ""),
            name=str(m.get("longName") or m.get("shortName") or ""),
            exchange=str(m.get("fullExchangeName") or m.get("exchangeName") or ""),
        )
