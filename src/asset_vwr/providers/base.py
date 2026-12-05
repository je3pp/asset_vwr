"""Provider plugin interface. See docs/PROVIDERS.md for a how-to."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from ..models import Asset, Bar, Quote


class ProviderError(Exception):
    """Raise for any recoverable fetch problem (network, rate limit, unknown symbol)."""


class Provider:
    """Base class for data providers.

    A provider gets its config ``options`` table and must implement
    ``fetch_bars``. ``fetch_quote`` is optional. Providers must be stateless
    across runs: the collector creates one instance per run and calls methods
    sequentially (no threading).
    """

    #: Intervals this provider understands, e.g. ("1d", "5m").
    supported_intervals: tuple = ("1d",)

    def __init__(self, name: str, options: Optional[Dict[str, Any]] = None):
        self.name = name
        self.options = options or {}

    def fetch_bars(self, asset: Asset, interval: str, start: Optional[datetime]) -> List[Bar]:
        """Return bars for ``asset`` from ``start`` (UTC, inclusive) to now.

        ``start`` is None for an initial backfill; the provider then decides how
        much history to return (usually via an option like ``backfill_days``).
        Returned bars must use ``asset.symbol`` (not the provider symbol) and
        ``interval``; ``ts`` is UTC epoch seconds, daily bars at 00:00 UTC of
        the trading date. Raise ``ProviderError`` on failure.
        """
        raise NotImplementedError

    def fetch_quote(self, asset: Asset) -> Optional[Quote]:
        """Optional: latest price / metadata. Called after ``fetch_bars``."""
        return None

    def close(self) -> None:
        """Optional: release resources at the end of a collector run."""
