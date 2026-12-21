"""0.5.4: exclude assets from the total for the session ('x' / 'X', D-060) and the
"x,X Exclude" footer hint that replaces "t RealTime" (D-061)."""
from asset_vwr import collector
from asset_vwr import portfolio as pf
from asset_vwr.config import load_config, parse_config
from asset_vwr.ui.app import AssetVwrApp
from test_edit_ui import _run, _wait, _write_cfg


def _cfg(tmp_path):
    """Fake provider prices every asset at 141 EUR."""
    data = {"general": {"cache_path": str(tmp_path / "c.sqlite")},
            "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
            "assets": [{"symbol": "AAA", "holdings": 10},       # 1,410
                       {"symbol": "BBB", "holdings": 2},        # 282
                       {"symbol": "WATCH"},                     # no holdings
                       {"symbol": "CCC", "holdings": 1}]}       # 141
    return parse_config(data)


def _status(app):
    return str(app.query_one("#status").render())


def _rows(app):
    return {app.cfg.assets[i].symbol: str(lbl.render()) for i, lbl in zip(app.shown, app.labels)}


async def _select(pilot, app, symbol):
    i = next(n for n, a in enumerate(app.cfg.assets) if a.symbol == symbol)
    await pilot.press("home")
    while app.selected != i:
        await pilot.press("down")


def _counted_sum(app):
    """Sum of the Value cells that still show a number (included assets)."""
    return sum(v.base_value for i, v in app.values.items()
               if v is not None and v.base_value is not None
               and app.cfg.assets[i].symbol not in app.excluded)


def test_without():
    v = pf.Value(1, 1.0, "EUR", 1.0, 1.0)
    vals = {0: v, 1: None, 2: v}
    assert pf.without(vals, {2}) == {0: v, 1: None}
    assert pf.without(vals, []) == vals


def test_exclude_total_shares_and_change(tmp_path):
    cfg = _cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        full = app.total
        assert full == 1410 + 282 + 141 and "excluded" not in _status(app)
        change_before = app._total_change()
        await _select(pilot, app, "AAA")
        await pilot.press("x")
        assert app.excluded == {"AAA"}
        assert app.total == 282 + 141 == _counted_sum(app)
        status = _status(app)
        assert "total 423 EUR" in status and "excluded" in status
        assert "AAA" not in status                           # only a hint, no names
        rows = _rows(app)
        assert "excl." in rows["AAA"] and "1,410" not in rows["AAA"]
        own = app.stats[0].change_pct                        # own change kept in the row
        assert (own is None and " - " in rows["AAA"]) or f"{own:+.2f}%" in rows["AAA"]
        assert "66.7%" in rows["BBB"] and "33.3%" in rows["CCC"]   # shares of 423
        title = str(app.query_one("#detail-title").render())
        assert "EXCLUDED FROM TOTAL" in title and "1,410.00 EUR" in title
        assert "of portfolio" not in title
        # total change: included assets only, the same sum the table's "Value chg" gives
        refs = {i: st.ref for i, st in app.stats.items()}
        diff, start, _ = pf.total_change(app._included(), refs, "EUR", app.rates)
        exp_start = sum(pf.scope_value(app.values[i], refs[i], "EUR", app.rates) for i in (1, 3))
        assert start == exp_start and diff == 282 + 141 - exp_start
        assert app.scope in status
        await pilot.press("X")
        assert not app.excluded and app.total == full
        assert "excluded" not in _status(app) and "EXCLUDED" not in str(
            app.query_one("#detail-title").render())

    _run(app, script)


def test_exclude_toggle_watch_only_and_all(tmp_path):
    cfg = _cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        full = app.total
        await _select(pilot, app, "WATCH")
        await pilot.press("x")                               # marker set anyway
        assert app.excluded == {"WATCH"} and app.total == full
        assert "excl." in _rows(app)["WATCH"] and "excluded" in _status(app)
        await pilot.press("x")                               # toggles back
        assert not app.excluded
        for sym in ("AAA", "BBB", "CCC"):
            await _select(pilot, app, sym)
            await pilot.press("x")
        assert app.total is None
        assert "all assets excluded" in _status(app) and "excluded" in _status(app)
        await pilot.press("X")
        assert app.total == full

    _run(app, script)


def test_exclude_private_sort_and_reload(tmp_path):
    cfg = _cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        while app.sort_mode != "value":
            await pilot.press("s")
        order = list(app.shown)
        await _select(pilot, app, "AAA")
        await pilot.press("x")
        assert app.shown == order                            # real value keeps the place
        await pilot.press("p")
        rows = _rows(app)
        assert "excl." in rows["AAA"] and pf.PRIVATE in rows["BBB"]
        assert "excluded" in _status(app)
        await pilot.press("p")
        await pilot.press("r")                               # reload keeps exclusions
        assert app.excluded == {"AAA"} and app.total == 282 + 141

    _run(app, script)


def test_footer_click_and_realtime_key(tmp_path):
    cfg = _cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        from textual.widgets._footer import FooterKey
        keys = {k.description: k for k in app.screen.query(FooterKey)}
        assert "Exclude" in keys and "RealTime" not in keys
        sym = app.asset.symbol
        await pilot.click(keys["Exclude"])
        assert app.excluded == {sym}
        await pilot.click(keys["Exclude"])
        assert not app.excluded
        await pilot.press("t")                               # still bound, no hint
        assert app.realtime
        await pilot.press("t")

    _run(app, script)


def test_exclusion_dropped_when_asset_deleted(tmp_path):
    p = _write_cfg(tmp_path)
    cfg = load_config(p)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        app.excluded = {"AAA", "CCC"}
        p.write_text(p.read_text().replace('[[assets]]\nsymbol = "CCC"\n', ""))
        new = load_config(p)
        assert [a.symbol for a in new.assets] == ["AAA", "BBB"]
        await app.apply_config(new)
        assert app.excluded == {"AAA"}
        assert await _wait(pilot, lambda: "excluded" in _status(app))

    _run(app, script)
