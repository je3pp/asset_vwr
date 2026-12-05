"""Headless Textual pilot tests (no pytest-asyncio needed)."""
import asyncio

from asset_vwr import collector
from asset_vwr.config import parse_config
from asset_vwr.ui.app import AssetVwrApp


def _run(app, script):
    async def go():
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await script(pilot)
    asyncio.run(go())


def test_navigation_view_and_scope(cfg):
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.view == "table" and app.selected == 0 and app.scope == "1D"
        await pilot.press("j", "j")
        assert app.selected == 2
        await pilot.press("k")
        assert app.selected == 1
        await pilot.press("plus")
        assert app.scope == "5D"
        assert "5D" in str(app.query_one("#left-title").render())      # scope shown on the left
        await pilot.press("tab")
        assert app.view == "chart" and app.scope == "5D"               # shared between views
        await pilot.press("minus", "minus", "minus")
        assert app.scope == "1D"                                       # clamped at narrowest
        for _ in range(10):
            await pilot.press("plus")
        assert app.scope == "MAX"                                      # clamped at widest
        await pilot.press("t")
        assert app.realtime
        await pilot.press("t", "r")
        assert not app.realtime
        setup = str(app.query_one("#setup").render())
        assert "config" not in setup and "cache" not in setup

    _run(app, script)


def test_page_home_end(tmp_path):
    cfg = parse_config({"general": {"cache_path": str(tmp_path / "c.sqlite")},
                        "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
                        "assets": [{"symbol": f"S{i:02d}"} for i in range(60)]})
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("end")
        assert app.selected == 59
        await pilot.press("home")
        assert app.selected == 0
        await pilot.press("pagedown")
        assert 5 < app.selected < 59
        first_page = app.selected
        await pilot.press("pageup")
        assert app.selected == 0 and first_page > 0

    _run(app, script)


def test_filter(tmp_path):
    cfg = parse_config({"general": {"cache_path": str(tmp_path / "c.sqlite")},
                        "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
                        "assets": [{"symbol": "SAP.DE", "name": "SAP SE"},
                                   {"symbol": "EBS.VI", "name": "Erste Group"},
                                   {"symbol": "AAPL"}]})
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("slash", "e", "r", "s", "v")     # 'v' must type, not toggle view
        await pilot.pause()
        assert app.view == "table"
        assert app.filter_text == "ersv" and app.shown == []
        await pilot.press("backspace")
        await pilot.pause()
        assert app.shown == [1] and app.selected == 1    # matches name "Erste Group"
        await pilot.press("enter")                         # back to the list
        await pilot.press("escape")
        await pilot.pause()
        assert app.shown == [0, 1, 2] and app.filter_text == ""
        assert app.selected == 1                           # selection kept

    _run(app, script)


def test_without_cache(cfg):
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.cache is None
        await pilot.press("tab", "r", "plus")      # must not crash

    _run(app, script)
