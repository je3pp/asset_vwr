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
        assert not app.query("#overview")                              # all-assets table gone (D-041)
        for st, v in zip(app.stats.values(), (3.0, -1.0, 2.0)):        # fake: same data for all
            st.change_pct = v
        await pilot.press("s")
        assert app.sort_mode == "best" and app.shown == [0, 2, 1]
        await pilot.press("s")
        assert app.sort_mode == "worst" and "worst" in _text(app, "#left-title")
        await pilot.press("s")
        assert app.sort_mode == "value" and app.shown == [0, 1, 2]     # no holdings: config order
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
    """D-029 / D-053: footer key hints in order of importance; Info is the last visible one."""
    shown = [(b.key_display or b.key, b.description) for b in AssetVwrApp.BINDINGS if b.show]
    assert [d for _, d in shown] == ["Quit", "View", "Scope", "Sort", "News", "Refresh",
                                     "Fetch (all)", "Exclude", "Private", "Filter", "Edit",
                                     "Info"]
    keys = dict((d, k) for k, d in shown)
    assert keys["Scope"] == "+,-" and keys["Fetch (all)"] == "f,F" and keys["Exclude"] == "x,X"


def _holdings_cfg(tmp_path, ui=None):
    """Fake provider: every asset is priced 141 (quote currency EUR unless overridden)."""
    data = {"general": {"cache_path": str(tmp_path / "c.sqlite")},
            "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
            "assets": [{"symbol": "AAA", "holdings": 10},                   # 1,410 EUR
                       {"symbol": "WATCHONLY"},                             # no holdings
                       {"symbol": "UUU", "currency": "USD", "holdings": 2},  # 282 USD / 141 = 2 EUR
                       {"symbol": "JJJ", "currency": "JPY", "holdings": 1},  # no EURJPY pair
                       {"symbol": "EURUSD", "type": "fx", "currency": "USD"}]}
    if ui:
        data["ui"] = ui
    return parse_config(data)


def test_holdings_values_total_and_sort(tmp_path):
    cfg = _holdings_cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.values[0].base_value == 1410 and app.values[1] is None
        assert abs(app.values[2].base_value - 2.0) < 1e-9 and app.values[3].base_value is None
        status = _text(app, "#status")
        assert "total 1,412 EUR (1 excl.)" in status
        title = _text(app, "#detail-title")                            # AAA selected
        assert "10 × 141.00 EUR = 1,410.00 EUR" in title
        rows = [str(lbl.render()) for lbl in app.labels]
        assert "1,410" in rows[0] and rows[1].rstrip().endswith("-") and "?" in rows[3]
        while app.sort_mode != "value":
            await pilot.press("s")
        assert app.shown == [0, 2, 3, 1, 4]       # 1,410 / 2 / not convertible / no holdings
        await pilot.press("home")
        await pilot.press("down", "down")         # JJJ
        assert app.selected == 3
        assert "? EUR" in _text(app, "#detail-title") and "no EURJPY pair" in _text(app, "#detail-title")

    _run(app, script)


def test_privacy_key(tmp_path):
    cfg = _holdings_cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert not app.private
        await pilot.press("p")
        assert app.private
        status = _text(app, "#status")
        assert "total ••• EUR" in status and "private" in status and "1,412" not in status
        title = _text(app, "#detail-title")
        assert "1,410" not in title and "•••" in title and "141.00" in title   # price stays
        rows = [str(lbl.render()) for lbl in app.labels]
        assert "1,410" not in rows[0] and "•••" in rows[0] and "%" in rows[0]
        await pilot.press("p")
        assert not app.private and "1,412" in _text(app, "#status")

    _run(app, script)


def test_start_private_and_fixed_width(tmp_path):
    cfg = _holdings_cfg(tmp_path, ui={"start_private": True, "list_width": 50})
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.private and "•••" in _text(app, "#status")
        assert app.query_one("#left").outer_size.width == 50

    _run(app, script)


def test_list_width_fixed_for_session(tmp_path):
    cfg = _holdings_cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        lay = app.layout
        w = app.query_one("#left").outer_size.width
        assert w == lay.width and lay.symbol >= len("WATCHONLY") and lay.value >= len("1,410")
        app.cfg.assets[0] = type(app.cfg.assets[0])(symbol="AAA", provider="fake", holdings=1e9)
        await pilot.press("r")
        await pilot.pause()
        assert app.layout is lay and app.query_one("#left").outer_size.width == w   # 'r' keeps width
        assert "141.0B" in str(app.labels[0].render())                       # compact instead

    _run(app, script)


def test_no_holdings_no_total(cfg):
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert "total" not in _text(app, "#status")
        assert app.layout.value == 0
        assert "holdings" not in _text(app, "#detail-title")

    _run(app, script)


def test_share_column_and_header(tmp_path):
    cfg = _holdings_cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        header = _text(app, "#list-header")
        assert "Symbol" in header and "1D %" in header and "Value" in header and "Share" in header
        await pilot.press("plus")
        assert "5D %" in _text(app, "#list-header")                    # follows the scope
        rows = [str(lbl.render()) for lbl in app.labels]
        assert rows[0].rstrip().endswith("99.9%")                      # 1,410 of 1,412
        assert rows[2].rstrip().endswith("0.1%")                       # 2 of 1,412
        assert rows[1].rstrip().endswith("-") and rows[3].rstrip().endswith("?")
        while app.sort_mode != "value":
            await pilot.press("s")
        assert "value/share" in _text(app, "#left-title")
        await pilot.press("p")
        rows = [str(lbl.render()) for lbl in app.labels]
        assert "99.9%" not in rows[0] and rows[0].count("•••") == 2

    _run(app, script)


def test_detail_block_and_scope_values(tmp_path):
    cfg = _holdings_cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        block = _text(app, "#detail-title")                            # AAA, EUR
        assert "AAA Inc" in block and "fake" in block and "data age" in block
        assert "10 × 141.00 EUR = 1,410.00 EUR · 99.9% of portfolio" in block
        assert "FX" not in block                                       # no conversion needed
        sc = app.query_one("#scopes")
        assert len(sc.columns) == 9
        row = sc.get_row_at(0)                                         # 1D: ref 140 (prev close)
        assert row[7] == "1,400" and "+10" in str(row[8])
        await pilot.press("down", "down")                              # UUU, USD via EURUSD
        block = _text(app, "#detail-title")
        assert "282.00 USD ≈ 2.00 EUR" in block and "EURUSD 141.0000" in block
        await pilot.press("p")
        block = _text(app, "#detail-title")
        assert "2.00 EUR" not in block and "of portfolio" not in block and "•••" in block
        assert app.query_one("#scopes").get_row_at(0)[7] == "•••"

    _run(app, script)


def test_scope_values_without_holdings(cfg):
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert "Value" not in _text(app, "#list-header") and "Symbol" in _text(app, "#list-header")
        row = app.query_one("#scopes").get_row_at(0)
        assert row[7] == "-" and row[8] == "-"
        assert "Position" not in _text(app, "#detail-title")

    _run(app, script)
