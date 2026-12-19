"""0.5.3: theme saved (D-055), total change (D-056), list min width (D-057),
edit screen opens on the viewer's asset (D-058) and lists A–Z (D-059)."""
from asset_vwr import collector
from asset_vwr import config_edit as ce
from asset_vwr import portfolio as pf
from asset_vwr.config import load_config
from asset_vwr.ui.app import AssetVwrApp
from test_edit_ui import _run, _wait, _write_cfg


# ------------------------------------------------------------------- theme
def test_set_ui_theme_text():
    t = '[ui]\ntheme = "nord"   # mine\nx = 1\n'
    assert ce.set_ui_theme(t, "dracula") == '[ui]\ntheme = "dracula"   # mine\nx = 1\n'
    assert ce.set_ui_theme(t, "nord") == t
    assert 'theme = "gruvbox"' in ce.set_ui_theme("# top\n", "gruvbox")
    crlf = ce.set_ui_theme("[ui]\r\nx = 1\r\n", "nord")
    assert "\r\n" in crlf and "\n" not in crlf.replace("\r\n", "")


def test_config_theme_default_and_invalid(tmp_path):
    p = _write_cfg(tmp_path)
    assert load_config(p).ui.theme == "textual-dark"
    p.write_text(p.read_text() + '\n[ui]\ntheme = ""\n')
    try:
        load_config(p)
    except Exception as exc:
        assert "theme" in str(exc)
    else:
        raise AssertionError("empty theme accepted")


def test_theme_from_config_and_saved_on_change(tmp_path):
    p = _write_cfg(tmp_path)
    p.write_text(p.read_text().replace("[providers.fake]", '[ui]\ntheme = "nord"\n\n[providers.fake]'))
    app = AssetVwrApp(load_config(p))

    async def script(pilot):
        assert app.theme == "nord"
        assert 'theme = "nord"' in p.read_text()          # start: nothing written
        app.theme = "gruvbox"                              # as the palette does
        assert await _wait(pilot, lambda: 'theme = "gruvbox"' in p.read_text())
        assert "# my config" in p.read_text() and load_config(p).ui.theme == "gruvbox"

    _run(app, script)


def test_unknown_theme_keeps_default(tmp_path):
    p = _write_cfg(tmp_path)
    p.write_text(p.read_text().replace("[providers.fake]", '[ui]\ntheme = "nope"\n\n[providers.fake]'))
    app = AssetVwrApp(load_config(p))

    async def script(pilot):
        assert app.theme == "textual-dark" and 'theme = "nope"' in p.read_text()

    _run(app, script)


# ------------------------------------------------------------ total change
def test_total_change():
    v1 = pf.Value(10, 12.0, "EUR", 120.0, 120.0)
    v2 = pf.Value(2, 50.0, "EUR", 100.0, 100.0)
    v3 = pf.Value(1, 5.0, "EUR", 5.0, 5.0)                # no reference price
    values = {0: v1, 1: v2, 2: None, 3: v3}
    refs = {0: 10.0, 1: 55.0, 2: 1.0}
    diff, start, excl = pf.total_change(values, refs, "EUR", {})
    assert diff == 20.0 - 10.0 and start == 100.0 + 110.0 and excl == 1
    assert pf.total_change({0: None}, {}, "EUR", {}) == (None, None, 0)


def test_status_shows_total_change(tmp_path):
    p = _write_cfg(tmp_path)
    cfg = load_config(p)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        status = str(app.query_one("#status").render())
        assert "total" in status and f"EUR (" in status and app.scope in status
        app.private = True
        app._render_status()
        assert f"{pf.PRIVATE} EUR ({pf.PRIVATE})" in str(app.query_one("#status").render())

    _run(app, script)


# -------------------------------------------------------------- list width
def test_list_layout_auto_min_width():
    lay = pf.list_layout(["AB"], [None], 200)
    assert lay.width == pf.LIST_AUTO_MIN_WIDTH == 28 and lay.width - 6 == 22
    assert pf.list_layout(["AB"], [None], 200, fixed=24).width == 24   # list_width wins


# ------------------------------------------------------------- edit screen
def _edit_cfg(tmp_path):
    p = _write_cfg(tmp_path)
    t = p.read_text()
    t = t.replace('symbol = "AAA"', 'symbol = "zeta"').replace('symbol = "CCC"', 'symbol = "Alpha"')
    p.write_text(t)
    return p


def test_edit_opens_on_selected_asset_sorted(tmp_path):
    p = _edit_cfg(tmp_path)                                # config order: zeta, BBB, Alpha
    app = AssetVwrApp(load_config(p))

    async def script(pilot):
        app.selected = 1                                   # BBB in the viewer
        await pilot.press("e")
        await pilot.pause()
        s = app.screen
        assert [s.rows[k].symbol for k in s.order] == ["Alpha", "BBB", "zeta"]
        assert s.rows[s.cur].symbol == "BBB"
        assert s.query_one("#edit-list").index == 1
        assert s.query_one("#f-symbol").value == "BBB"
        await pilot.press("shift+up")                      # A–Z: no move
        await pilot.pause()
        assert [r.symbol for r in s.rows] == ["zeta", "BBB", "Alpha"]
        await pilot.press("o")                             # config order
        await pilot.pause()
        assert s.order == [0, 1, 2] and s.query_one("#edit-list").index == 1
        assert s.rows[s.cur].symbol == "BBB"
        await pilot.press("down")
        await pilot.pause()
        assert s.query_one("#f-symbol").value == "Alpha"

    _run(app, script)
