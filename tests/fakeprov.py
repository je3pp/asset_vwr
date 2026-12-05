"""Out-of-tree style test provider, referenced in config as type = "fakeprov:FakeProvider"."""
from __future__ import annotations

import calendar
import time
from typing import List

from asset_vwr.models import DAILY, Bar, Quote
from asset_vwr.providers.base import Provider, ProviderError

CALLS: List[tuple] = []


def daily_ts(days_ago: int) -> int:
    t = time.gmtime(time.time() - days_ago * 86400)
    return calendar.timegm((t.tm_year, t.tm_mon, t.tm_mday, 0, 0, 0))


class FakeProvider(Provider):
    supported_intervals = (DAILY, "5m")

    def fetch_bars(self, asset, interval, start):
        CALLS.append((asset.symbol, interval, start))
        if asset.symbol == "BROKEN":
            raise ProviderError("simulated failure")
        if interval == DAILY:
            return [Bar(asset.symbol, DAILY, daily_ts(d), 100 + (40 - d), 102 + (40 - d),
                        99 + (40 - d), 101 + (40 - d), 1000) for d in range(40, -1, -1)]
        now = int(time.time()) // 300 * 300
        return [Bar(asset.symbol, interval, now - i * 300, 140, 141, 139, 140.5, 10)
                for i in range(12, -1, -1)]

    def fetch_quote(self, asset):
        if asset.symbol == "BADQUOTE":
            raise TypeError("int() argument must be a string ... not 'Timestamp'")
        return Quote(asset.symbol, price=141.0, market_time=int(time.time()),
                     currency="EUR", name=f"{asset.symbol} Inc")
