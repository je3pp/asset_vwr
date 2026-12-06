import calendar

import pytest

pd = pytest.importorskip("pandas")
pytest.importorskip("yfinance")

from asset_vwr.providers import create_provider  # noqa: E402
from asset_vwr.models import Asset  # noqa: E402
from asset_vwr.providers.yahoo import YahooProvider, _epoch  # noqa: E402


def _frame(index):
    return pd.DataFrame({"Open": [1.0, 2.0], "High": [1.5, 2.5], "Low": [0.5, 1.5],
                         "Close": [1.2, float("nan")], "Volume": [10, 20]}, index=index)


def test_daily_frame_uses_trading_date_utc_midnight():
    idx = pd.DatetimeIndex(["2026-12-03 00:00", "2026-12-04 00:00"]).tz_localize("Europe/Berlin")
    bars = YahooProvider.frame_to_bars(_frame(idx), "SAP.DE", "1d")
    assert len(bars) == 1                                    # NaN close dropped
    assert bars[0].ts == calendar.timegm((2026, 12, 3, 0, 0, 0))


def test_fx_weekend_daily_bar_dropped():
    """D-022: Yahoo's flat Sunday bar for FX pairs is dropped (daily only)."""
    idx = pd.DatetimeIndex(["2026-12-04 00:00", "2026-12-06 00:00"]).tz_localize("Europe/London")
    df = pd.DataFrame({"Open": [0.92, 0.9231], "High": [0.93, 0.9231], "Low": [0.91, 0.9231],
                       "Close": [0.922, 0.9231], "Volume": [0, 0]}, index=idx)
    assert len(YahooProvider.frame_to_bars(df, "EURCHF", "1d")) == 2            # stocks: unchanged
    bars = YahooProvider.frame_to_bars(df, "EURCHF", "1d", skip_weekend=True)
    assert [b.ts for b in bars] == [calendar.timegm((2026, 12, 4, 0, 0, 0))]
    idx5 = pd.DatetimeIndex(["2026-12-06 22:00", "2026-12-06 22:05"]).tz_localize("UTC")
    assert len(YahooProvider.frame_to_bars(_frame(idx5), "EURCHF", "5m", skip_weekend=True)) == 1


def test_intraday_frame_epoch():
    idx = pd.DatetimeIndex(["2026-12-04 09:00", "2026-12-04 09:05"]).tz_localize("Europe/Vienna")
    bars = YahooProvider.frame_to_bars(_frame(idx), "EBS.VI", "5m")
    assert bars[0].ts == int(idx[0].timestamp())


def test_registry_and_clamp():
    p = create_provider("yahoo", "yahoo", {"request_delay": 0})
    from datetime import datetime, timedelta, timezone
    old = datetime.now(timezone.utc) - timedelta(days=400)
    assert (datetime.now(timezone.utc) - p._clamp_start("5m", old)).days <= 59
    assert (datetime.now(timezone.utc) - p._clamp_start("1d", None)).days >= 3649


def test_epoch_handles_int_and_timestamp():
    ts = pd.Timestamp("2026-12-04 17:39:33", tz="Europe/Berlin")   # yfinance >= 1.8
    assert _epoch(ts) == calendar.timegm((2026, 12, 4, 16, 39, 33))
    assert _epoch(1796402373) == 1796402373                        # yfinance 1.2
    assert _epoch(1796402373.7) == 1796402373
    assert _epoch(None) is None and _epoch("") is None and _epoch("x") is None


@pytest.mark.parametrize("rmt", [
    1796402373,
    pd.Timestamp(1796402373, unit="s", tz="UTC").tz_convert("Europe/Berlin"),
    None,
])
def test_fetch_quote_metadata_types(rmt):
    p = YahooProvider("yahoo", {"request_delay": 0})
    a = Asset("SAP.DE", "yahoo")
    p._meta["SAP.DE"] = {"regularMarketPrice": 191.06, "regularMarketTime": rmt,
                         "currency": "EUR", "longName": "SAP SE", "fullExchangeName": "XETRA"}
    q = p.fetch_quote(a)
    assert q.price == 191.06 and q.currency == "EUR" and q.name == "SAP SE"
    assert q.market_time == (None if rmt is None else 1796402373)
