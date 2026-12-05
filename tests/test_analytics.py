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
