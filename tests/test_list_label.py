"""0.5.2: the list shows the symbol or the name (D-054). Headless Textual pilot."""
import asyncio

import pytest

from asset_vwr import collector
from asset_vwr.analytics import sort_indices
from asset_vwr.config import ConfigError, parse_config
from asset_vwr.models import Asset
from asset_vwr.portfolio import fit_label, list_header, list_layout
from asset_vwr.ui.app import AssetVwrApp


def _cfg(tmp_path, ui=None):
    data = {"general": {"cache_path": str(tmp_path / "c.sqlite")},
            "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
            "assets": [
                {"symbol": "IE00B4L5Y983",
                 "name": "iShares Core MSCI World UCITS ETF USD (Acc)"},   # long config name
                {"symbol": "ZZZ"},                                       # provider: "ZZZ Inc"
                {"symbol": "AT0000A00"},                                 # provider: "AT0000A00 Inc"
            ]}
    if ui:
        data["ui"] = ui
    return parse_config(data)


def _run(app, script, size=(140, 40)):
    async def go():
        async with app.run_test(size=size) as pilot:
            await pilot.pause()
            await script(pilot)
    asyncio.run(go())


def _rows(app):
    return [str(lbl.render()) for lbl in app.labels]


# ------------------------------------------------------------------ pure functions
def test_fit_label():
    assert fit_label("short", 16) == "short"
    assert fit_label("x" * 16, 16) == "x" * 16
    assert fit_label("iShares Core MSCI World", 16) == "iShares Core MS…"
    assert len(fit_label("iShares Core MSCI World", 16)) == 16
    assert fit_label("a  b\nc", 16) == "a b c"                  # provider whitespace
    assert fit_label("Word endsxx here", 10) == "Word ends…"
    assert fit_label("Word  ends here", 6) == "Word…"           # no blank before …


def test_list_header_label():
    lay = list_layout(["AAA"], [None], 140)
    assert list_header(lay, "1D").startswith("Symbol")
    assert list_header(lay, "1D", "Name").startswith("Name  ")


def test_sort_alpha_by_label():
    assets = [Asset("B", "p"), Asset("A", "p"), Asset("C", "p")]
    assert sort_indices(assets, {}, [0, 1, 2], "alpha") == [1, 0, 2]
    labels = {0: "zeta", 1: "Omega", 2: "alpha"}
    assert sort_indices(assets, {}, [0, 1, 2], "alpha", labels=labels) == [2, 1, 0]


def test_config_list_label_and_name_width(tmp_path):
    cfg = _cfg(tmp_path)
    assert cfg.ui.list_label == "symbol" and cfg.ui.name_width == 16
    cfg = _cfg(tmp_path, {"list_label": "name", "name_width": 20})
    assert cfg.ui.list_label == "name" and cfg.ui.name_width == 20
    for bad in ({"list_label": "isin"}, {"name_width": 7}, {"name_width": 41},
                {"name_width": "16"}, {"name_width": True}, {"name_width": 16.0}):
        with pytest.raises(ConfigError):
            _cfg(tmp_path, bad)


# ------------------------------------------------------------------ viewer
def test_toggle_key_header_click_width_and_sort(tmp_path):
    cfg = _cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        rows = _rows(app)
        assert rows[0].startswith("IE00B4L5Y983") and app.list_label == "symbol"
        assert str(app.query_one("#list-header").render()).startswith("Symbol")
        w_symbol = app.layout.width

        await pilot.press("l")                                         # key
        await pilot.pause()
        assert app.list_label == "name"
        rows = _rows(app)
        assert rows[0].startswith("iShares Core MS…")                  # config name, 16 chars
        assert rows[1].startswith("ZZZ Inc")                           # provider name
        assert str(app.query_one("#list-header").render()).startswith("Name")
        assert app.layout.symbol == 16 and app.layout.width == 6 + 16 + 1 + 8   # > 28 (D-057)
        assert cfg.ui.list_label == "symbol"                           # config not changed

        await pilot.press("s")                                         # config -> A-Z
        await pilot.pause()
        assert app.sort_mode == "alpha"
        assert _rows(app)[0].startswith("AT0000A00 Inc")               # "AT..." < "iShares"
        assert _rows(app)[2].startswith("ZZZ Inc")

        await pilot.click("#list-header")                              # mouse
        await pilot.pause()
        assert app.list_label == "symbol" and app.layout.width == w_symbol
        assert [r.split()[0] for r in _rows(app)] == ["AT0000A00", "IE00B4L5Y983", "ZZZ"]

        await pilot.press("i")
        await pilot.pause()
        assert "l       list shows symbol / name (now: symbol" in str(
            app.screen.query_one("#info").render())

    _run(app, script)


def test_config_name_mode_and_name_width(tmp_path):
    cfg = _cfg(tmp_path, {"list_label": "name", "name_width": 10})
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        rows = _rows(app)
        assert app.list_label == "name"
        assert rows[0].startswith("iShares C… ")                       # 10 chars + gap
        assert rows[2].startswith("AT0000A00…")
        assert app.layout.symbol == 13            # 28-wide pane (D-057): 28 - 6 - 1 - 8

    _run(app, script)


def test_name_mode_without_cache_falls_back_to_symbol(tmp_path):
    cfg = _cfg(tmp_path, {"list_label": "name"})                        # no collector run
    app = AssetVwrApp(cfg)

    async def script(pilot):
        rows = _rows(app)
        assert rows[0].startswith("iShares Core MS…")                  # config name
        assert rows[1].startswith("ZZZ ")                              # no provider name yet

    _run(app, script)


def test_fixed_list_width_cuts_names_with_ellipsis(tmp_path):
    cfg = _cfg(tmp_path, {"list_label": "name", "list_width": 24})
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        sw = app.layout.symbol
        assert sw < 16
        first = _rows(app)[0][:sw]
        assert first.rstrip().endswith("…") and len(first) == sw     # cut, still aligned
        assert _rows(app)[0][sw] == " "

    _run(app, script)


def test_edit_save_keeps_label_mode(tmp_path):
    cfg = _cfg(tmp_path)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("l")
        await pilot.pause()
        await app.apply_config(_cfg(tmp_path))                         # as after an edit save
        await pilot.pause()
        assert app.list_label == "name" and _rows(app)[0].startswith("iShares Core MS…")

    _run(app, script)
