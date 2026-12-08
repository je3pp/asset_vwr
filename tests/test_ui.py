"""Headless Textual pilot tests (no pytest-asyncio needed)."""
import asyncio

from textual.widgets import Header, Input

from asset_vwr import __version__, collector
from asset_vwr.config import parse_config
from asset_vwr.ui.app import AssetList, AssetVwrApp, DetailPane, InfoScreen, NoBrowserScreen


def _run(app, script):
    async def go():
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await script(pilot)
    asyncio.run(go())


def _text(app, selector):
    return str(app.query_one(selector).render())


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
        assert "5D" in _text(app, "#left-title")                        # scope shown on the left
        await pilot.press("space")
        assert app.view == "chart" and app.scope == "5D"               # shared between views
        await pilot.press("space")
        assert app.view == "table"
        await pilot.press("v")
        assert app.view == "table"                                     # 'v' removed (D-019)
        await pilot.press("minus", "minus", "minus")
        assert app.scope == "1D"                                       # clamped at narrowest
        for _ in range(10):
            await pilot.press("plus")
        assert app.scope == "MAX"                                      # clamped at widest
        await pilot.press("t")
        assert app.realtime
        await pilot.press("t", "r")
        assert not app.realtime

    _run(app, script)


def test_top_bar(cfg):
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert not app.query(Header)                                   # no Textual Header (D-018)
        assert f"v{__version__}" in _text(app, "#topbar #brand")
        assert "scope 1D" in _text(app, "#topbar #status")
        assert "view" not in _text(app, "#status")
        await pilot.press("plus")
        assert "scope 5D" in _text(app, "#status")
        assert not app.query("#setup") and not app.query("#setup-box")  # setup moved to 'i'

    _run(app, script)


def test_focus_tab_and_navigation(cfg):
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        detail = app.query_one("#detail", DetailPane)
        assets = app.query_one("#assets", AssetList)
        assert app.focused is detail                                   # start focus: right pane
        await pilot.press("down", "down")
        assert app.selected == 2                                       # arrows work from the right
        await pilot.press("home")
        assert app.selected == 0
        await pilot.press("end")
        assert app.selected == 2
        await pilot.press("tab")
        assert app.focused is assets                                   # Tab: other pane
        await pilot.press("up")
        assert app.selected == 1
        await pilot.press("tab")
        assert app.focused is detail
        assert app.view == "table"                                     # Tab no longer toggles
        # palette "Maximize" acts on the focused pane; Esc restores
        app.screen.action_maximize()
        await pilot.pause()
        assert app.screen.maximized is detail
        await pilot.press("escape")
        await pilot.pause()
        assert app.screen.maximized is None
        # filter returns focus to the pane that had it
        await pilot.press("slash", "b", "enter")
        await pilot.pause()
        assert app.focused is detail and app.filter_text == "b"

    _run(app, script)


def test_info_screen(cfg):
    collector.run(cfg)
    collector.run(cfg, assets=["AAA"])                                 # partial last run
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("i")
        await pilot.pause()
        assert isinstance(app.screen, InfoScreen)
        text = app.screen.text
        assert "fake" in text and "intervals" in text and __version__ in text
        assert str(cfg.cache_path) in text                             # paths shown (D-016)
        assert "partial: 1/3" in text                                  # D-020
        assert "© 2026 Javor Evstatiev <javor.evstatiev@3pplus.at> · BSD-3-Clause" in text  # D-025
        await pilot.press("plus", "s")                                 # main keys inactive
        assert app.scope == "1D" and app.sort_mode == "config"
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, InfoScreen)
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("q")                                         # q closes, does not quit
        await pilot.pause()
        assert not isinstance(app.screen, InfoScreen) and app.is_running
        await pilot.press("i")
        await pilot.pause()
        await pilot.press("i")
        await pilot.pause()
        assert not isinstance(app.screen, InfoScreen)
        assert app.focused is app.query_one("#detail")                 # focus restored

    _run(app, script)


def test_sort(tmp_path):
    cfg = parse_config({"general": {"cache_path": str(tmp_path / "c.sqlite")},
                        "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
                        "assets": [{"symbol": "ccc"}, {"symbol": "AAA"}, {"symbol": "BBB"}]})
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.sort_mode == "config" and app.shown == [0, 1, 2]
        await pilot.press("down")
        assert app.selected == 1                                       # AAA
        await pilot.press("s")
        assert app.sort_mode == "alpha" and app.shown == [1, 2, 0]    # AAA BBB ccc
        assert app.selected == 1                                       # selection follows asset
        assert app.query_one("#assets", AssetList).index == 0
        assert "A-Z" in _text(app, "#left-title")
        rows = app.query_one("#overview").get_column_at(0)
        assert list(rows) == ["AAA", "BBB", "ccc"]                     # table uses list order
        for st, v in zip(app.stats.values(), (3.0, -1.0, 2.0)):        # fake: same data for all
            st.change_pct = v
        await pilot.press("s")
        assert app.sort_mode == "best" and app.shown == [0, 2, 1]
        await pilot.press("s")
        assert app.sort_mode == "worst" and "worst" in _text(app, "#left-title")
        await pilot.press("s")
        assert app.sort_mode == "config" and app.shown == [0, 1, 2]
        assert "·" in _text(app, "#left-title") and "A-Z" not in _text(app, "#left-title")
        await pilot.press("s", "slash", "b", "enter")                  # sort + filter combine
        await pilot.pause()
        assert app.shown == [2]

    _run(app, script)


def test_default_sort_config(tmp_path):
    cfg = parse_config({"general": {"cache_path": str(tmp_path / "c.sqlite")},
                        "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
                        "assets": [{"symbol": "B"}, {"symbol": "A"}],
                        "ui": {"default_sort": "alpha"}})
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.sort_mode == "alpha" and app.shown == [1, 0]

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
        await pilot.press("slash", "e", "r", "s", "v")     # 's' must type, not sort
        await pilot.pause()
        assert app.view == "table" and app.sort_mode == "config"
        assert app.filter_text == "ersv" and app.shown == []
        await pilot.press("backspace")
        await pilot.pause()
        assert app.shown == [1] and app.selected == 1    # matches name "Erste Group"
        await pilot.press("enter")                         # back to the previous pane
        await pilot.press("escape")
        await pilot.pause()
        assert app.shown == [0, 1, 2] and app.filter_text == ""
        assert app.selected == 1                           # selection kept
        await pilot.press("slash", "p", " ", "s", "i")    # space and 'i' type, too
        await pilot.pause()
        assert isinstance(app.focused, Input)
        assert app.query_one("#filter", Input).value == "p si"
        assert app.view == "table" and not isinstance(app.screen, InfoScreen)

    _run(app, script)


def test_without_cache(cfg):
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.cache is None
        await pilot.press("space", "r", "plus", "s", "tab")    # must not crash
        await pilot.press("i")
        await pilot.pause()
        assert isinstance(app.screen, InfoScreen)
        assert "last run: never" in app.screen.text and "(missing)" in app.screen.text

    _run(app, script)


def test_news_key_opens_browser(cfg, monkeypatch):
    """D-024: 'n' opens the search URL when a desktop is available."""
    from asset_vwr import news
    collector.run(cfg)
    opened = []
    monkeypatch.setattr(news, "has_desktop", lambda *a: True)
    monkeypatch.setattr(news, "needs_suspend", lambda *a: False)
    monkeypatch.setattr(news, "open_default", lambda url, *a: opened.append(url) or True)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("n")
        await pilot.pause()
        assert not isinstance(app.screen, NoBrowserScreen)
        a = cfg.assets[0]
        assert len(opened) == 1 and opened[0].startswith("https://www.google.com/search?q=")
        assert a.symbol.replace(".", "") in opened[0].replace(".", "")
        assert opened[0].endswith("news+current+price")

    _run(app, script)


def test_news_key_without_browser(cfg, monkeypatch):
    """D-024: no desktop -> pop-up with the URL to copy; nothing is opened."""
    from asset_vwr import news
    collector.run(cfg)
    opened = []
    monkeypatch.setattr(news, "has_desktop", lambda *a: False)
    monkeypatch.setattr(news, "open_default", lambda url, *a: opened.append(url) or True)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("n")
        await pilot.pause()
        assert isinstance(app.screen, NoBrowserScreen) and not opened
        assert app.screen.url == app.news_url() and app.screen.url in app.screen.text
        assert "No browser configured" == NoBrowserScreen.TITLE
        await pilot.press("q")                                         # closes, does not quit
        await pilot.pause()
        assert not isinstance(app.screen, NoBrowserScreen) and app.is_running
        # browser reported failure -> same pop-up
        monkeypatch.setattr(news, "has_desktop", lambda *a: True)
        monkeypatch.setattr(news, "open_default", lambda url, *a: False)
        await pilot.press("n")
        await pilot.pause()
        assert isinstance(app.screen, NoBrowserScreen)
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, NoBrowserScreen)

    _run(app, script)



def test_footer_order_info_last():
    """D-029: footer key hints in order of importance; Info is the last visible one."""
    shown = [b.description for b in AssetVwrApp.BINDINGS if b.show]
    assert shown == ["Quit", "Table/Chart", "+Scope", "-Scope", "Sort", "News", "Refresh",
                     "Real-time", "Filter", "Info"]
