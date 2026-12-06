from asset_vwr import analytics as an
from asset_vwr import collector
from asset_vwr.cache import Cache


def test_stats_and_chart(cfg):
    collector.run(cfg)
    c = Cache.open_ro(cfg.cache_path)
    a = cfg.assets[0]
    p = cfg.providers["fake"]
    st = an.compute_stats(c, a, p, "1D")
    assert st.price == 141.0                 # quote is freshest
    assert st.ref == 140                     # previous daily close (101 + 39)
    assert round(st.change_pct, 4) == round((141 - 140) / 140 * 100, 4)
    st1m = an.compute_stats(c, a, p, "1M")
    assert st1m.volume == 1000 * 30 or st1m.volume == 1000 * 31
    assert st1m.high >= st1m.low
    for scope in an.SCOPE_KEYS:
        an.compute_stats(c, a, p, scope)
    st5 = an.compute_stats(c, a, p, "5D")
    assert st5.ref == 101 + 35                 # close before the last 5 daily bars
    assert st5.volume == 5000
    stmax = an.compute_stats(c, a, p, "MAX")
    assert stmax.ref == 100                    # first bar's open

    bars, iv = an.chart_series(c, a, p, "1D")
    assert iv == "5m" and len(bars) >= 2
    bars, iv = an.chart_series(c, a, p, "5D")
    assert iv == "5m"
    bars, iv = an.chart_series(c, a, p, "1M")
    assert iv == "1d" and 28 <= len(bars) <= 33
    bars, iv = an.chart_series(c, a, p, "MAX")
    assert len(bars) == 41


def test_formatting():
    assert an.fmt_pct(1.234) == "+1.23%"
    assert an.fmt_volume(1_500_000) == "1.50M"
    assert an.fmt_num(0.00012345) == "0.00012345"
    assert an.fmt_num(None) == "-"
    assert an.fmt_age(100, now=130) == "30s"
    assert an.fmt_age(0, now=3 * 86400) == "3d"


def test_sort_indices():
    from asset_vwr.models import Asset
    assets = [Asset("ccc", "p"), Asset("AAA", "p"), Asset("BBB", "p"), Asset("DDD", "p")]
    stats = {0: an.Stats(change_pct=1.0), 1: an.Stats(change_pct=-2.0),
             2: an.Stats(change_pct=1.0), 3: an.Stats()}          # DDD: no data
    assert an.sort_indices(assets, stats, [3, 2, 1, 0], "config") == [0, 1, 2, 3]
    assert an.sort_indices(assets, stats, range(4), "alpha") == [1, 2, 0, 3]
    assert an.sort_indices(assets, stats, range(4), "best") == [0, 2, 1, 3]   # tie: config order
    assert an.sort_indices(assets, stats, range(4), "worst") == [1, 0, 2, 3]  # no data last
    assert an.sort_indices(assets, {}, [2, 0], "best") == [0, 2]              # no stats at all
    assert an.sort_indices(assets, stats, [2, 1], "alpha") == [1, 2]          # subset (filter)


def test_fx_formatting():
    """D-022: fx prices with 4 decimals, override via decimals, no fx volume."""
    from asset_vwr.models import Asset
    fx = Asset("EURUSD", "y", type="fx", provider_symbol="EURUSD=X")
    jpy = Asset("EURJPY", "y", type="fx", decimals=2)
    st = Asset("SAP.DE", "y")
    assert an.price_digits(fx) == 4 and an.fmt_num(1.08131, an.price_digits(fx)) == "1.0813"
    assert an.fmt_num(0.8612, an.price_digits(fx)) == "0.8612"
    assert an.price_digits(jpy) == 2 and an.fmt_num(168.456, 2) == "168.46"
    assert an.price_digits(st) is None and an.price_digits(None) is None
    assert an.fmt_num(1.08131, an.price_digits(st)) == "1.08"     # unchanged for stocks
    assert not an.has_volume(fx) and an.has_volume(st) and an.has_volume(None)
