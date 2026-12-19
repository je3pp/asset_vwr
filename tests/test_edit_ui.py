"""Edit screen 'e' and fetch keys 'f' / 'F' (D-044 ... D-050). Headless Textual pilot."""
import asyncio
import os
import sys
from pathlib import Path

from textual.widgets import Input, ListView, Select

from asset_vwr import collector
from asset_vwr import config_edit as ce
from asset_vwr.config import load_config
from asset_vwr.ui.app import AssetVwrApp
from asset_vwr.ui.dialogs import ConfirmScreen, FetchScreen
from asset_vwr.ui.edit import EditScreen

TESTS = Path(__file__).parent

ECHO = ("import sys; print('collector', ' '.join(sys.argv[1:])); "
        "sys.exit(1 if 'BAD' in sys.argv else 0)")


def _write_cfg(tmp_path, extra="", collector_cmd=None):
    cmd = ""
    if collector_cmd is not None:
        items = ", ".join('"%s"' % c.replace("\\", "\\\\").replace('"', '\\"')
                          for c in collector_cmd)
        cmd = f"collector_cmd = [{items}]\n"
    text = (
        "# my config\n"
        "[general]\n"
        f'cache_path = "{(tmp_path / "c.sqlite").as_posix()}"\n'
        f"{cmd}\n"
        "[providers.fake]\n"
        'type = "fakeprov:FakeProvider"\n\n'
        "[[assets]]\n"
        'symbol = "AAA"\n'
        "holdings = 10          # my shares\n\n"
        "[[assets]]\n"
        'symbol = "BBB"\n'
        'type = "etf"\n\n'
        "# watch list below\n"
        "[[assets]]\n"
        'symbol = "CCC"\n'
        f"{extra}"
        "\n# end of file\n"
    )
    p = tmp_path / "config.toml"
    p.write_text(text, encoding="utf-8")
    return p


def _run(app, script):
    async def go():
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await script(pilot)
    asyncio.run(go())


async def _wait(pilot, cond, n=100):
    for _ in range(n):
        if cond():
            return True
        await pilot.pause(0.05)
    return cond()


def _form(app, field):
    return app.screen.query_one(f"#f-{field}")


async def _type(pilot, app, field, text):
    inp = _form(app, field)
    inp.focus()
    inp.value = text
    await pilot.pause()


def test_edit_open_cancel_and_privacy(tmp_path):
    p = _write_cfg(tmp_path)
    cfg = load_config(p)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("p")                                         # private on
        await pilot.press("e")
        await pilot.pause()
        assert isinstance(app.screen, EditScreen)
        assert _form(app, "symbol").value == "AAA"
        assert _form(app, "holdings").value == "10"                    # not masked (D-049)
        await pilot.press("s", "plus", "q")                            # viewer keys inactive
        assert isinstance(app.screen, EditScreen) and app.scope == "1D"
        await pilot.press("down")
        assert _form(app, "symbol").value == "BBB" and _form(app, "type").value == "etf"
        await pilot.press("escape")                                    # unchanged: closes
        await pilot.pause()
        assert not isinstance(app.screen, EditScreen)
        assert p.read_text() == ce.read_text(p) and not ce.backup_path(p).exists()

    _run(app, script)


def test_edit_modify_save_keeps_comments(tmp_path):
    p = _write_cfg(tmp_path)
    original = p.read_text()
    cfg = load_config(p)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("e")
        await pilot.pause()
        await pilot.press("enter")                                     # edit AAA in the form
        assert isinstance(app.screen.focused, Input)
        await _type(pilot, app, "holdings", "12,5")
        await _type(pilot, app, "name", "Triple A")
        assert "*" in str(app.screen.query_one("#edit-list", ListView).children[0]
                          .query_one("Label").render())                # changed marker
        await pilot.press("escape")                                    # form -> list
        assert app.screen.focused is app.screen.query_one("#edit-list")
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert not isinstance(app.screen, EditScreen)                  # no fetch prompt
        text = p.read_text()
        assert "holdings = 12.5          # my shares" in text
        assert 'name = "Triple A"' in text and "# watch list below" in text
        assert text.endswith("\n# end of file\n")
        assert ce.backup_path(p).read_text() == original
        assert app.cfg.assets[0].holdings == 12.5                      # viewer reloaded
        assert app.cfg.assets[0].name == "Triple A"

    _run(app, script)


def test_edit_add_delete_move_and_fetch_prompt(tmp_path):
    p = _write_cfg(tmp_path, collector_cmd=[sys.executable, "-c", ECHO])
    cfg = load_config(p)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("e")
        await pilot.pause()
        await pilot.press("o")                     # config order: Shift+arrows move (D-059)
        await pilot.pause()
        await pilot.press("a")                                         # after AAA
        await pilot.pause()
        assert app.screen.cur == 1 and isinstance(app.screen.focused, Input)
        await _type(pilot, app, "symbol", "NEW")
        app.screen.query_one("#f-type", Select).value = "crypto"
        await pilot.pause()
        assert app.screen.rows[1].type == "crypto"
        await pilot.press("escape")                                    # back to the list
        await pilot.press("down")                                      # BBB
        await pilot.press("d")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen) and "cached data stays" in app.screen.text
        await pilot.press("y")
        await pilot.pause()
        assert [r.symbol for r in app.screen.rows] == ["AAA", "NEW", "CCC"]
        await pilot.press("shift+up")                                  # CCC above NEW
        await pilot.pause()
        assert [r.symbol for r in app.screen.rows] == ["AAA", "CCC", "NEW"]
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen) and "NEW" in app.screen.text  # fetch?
        text = p.read_text()
        assert [a.symbol for a in load_config(p).assets] == ["AAA", "CCC", "NEW"]
        assert "BBB" not in text and "# end of file" in text
        assert [a.symbol for a in app.cfg.assets] == ["AAA", "CCC", "NEW"]
        assert app.layout is not None                                  # sized again (D-050)
        await pilot.press("y")
        await pilot.pause()
        assert isinstance(app.screen, FetchScreen)
        run = app.fetch_run
        assert await _wait(pilot, lambda: not run.running)
        assert run.args[-2:] == ["-a", "NEW"] and "-v" in run.args
        assert any("collector -c" in ln for ln in run.lines) and run.ok

    _run(app, script)


def test_edit_errors_rename_and_conflict(tmp_path):
    p = _write_cfg(tmp_path)
    cfg = load_config(p)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("e")
        await pilot.pause()
        await _type(pilot, app, "holdings", "-3")
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert isinstance(app.screen, EditScreen)
        assert "holdings must be a number" in str(app.screen.query_one("#edit-msg").render())
        await _type(pilot, app, "holdings", "10")
        await _type(pilot, app, "symbol", "AAB")                       # rename
        await pilot.press("ctrl+s")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen) and "AAA → AAB" in app.screen.text
        await pilot.press("n")                                         # not saved
        await pilot.pause()
        assert isinstance(app.screen, EditScreen) and "AAB" not in p.read_text()
        p.write_text(p.read_text() + "# edited by hand\n")             # changed on disk
        await pilot.press("ctrl+s")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        assert isinstance(app.screen, EditScreen)
        assert "changed on disk" in str(app.screen.query_one("#edit-msg").render())
        assert "AAB" not in p.read_text()
        app.screen.query_one("#edit-list").focus()
        await pilot.press("escape")                                    # unsaved: ask
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("y")
        await pilot.pause()
        assert not isinstance(app.screen, (EditScreen, ConfirmScreen))

    _run(app, script)


def test_edit_without_config_file(cfg):
    app = AssetVwrApp(cfg)                                             # path does not exist

    async def script(pilot):
        await pilot.press("e")
        await pilot.pause()
        assert not isinstance(app.screen, EditScreen)

    _run(app, script)


def test_fetch_keys(tmp_path):
    p = _write_cfg(tmp_path, collector_cmd=[sys.executable, "-c", ECHO])
    cfg = load_config(p)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.press("down")                                      # BBB
        await pilot.press("f")
        await pilot.pause()
        assert isinstance(app.screen, FetchScreen)
        run = app.fetch_run
        assert await _wait(pilot, lambda: not run.running)
        assert run.args[-2:] == ["-a", "BBB"] and run.ok
        assert "finished: ok" in str(app.screen.query_one("#fetch-result").render())
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("F")                                         # all: asks first
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen) and "3 assets" in app.screen.text
        await pilot.press("n")
        await pilot.pause()
        assert app.fetch_run is run                                    # nothing started
        await pilot.press("F")
        await pilot.pause()
        await pilot.press("y")
        await pilot.pause()
        run2 = app.fetch_run
        assert run2 is not run and "-a" not in run2.args
        assert await _wait(pilot, lambda: not run2.running) and run2.ok

    _run(app, script)


def test_fetch_one_at_a_time_and_missing_collector(tmp_path, monkeypatch):
    slow = "import time; print('working', flush=True); time.sleep(30)"
    p = _write_cfg(tmp_path, collector_cmd=[sys.executable, "-c", slow])
    app = AssetVwrApp(load_config(p))

    async def script(pilot):
        await pilot.press("f")
        await pilot.pause()
        run = app.fetch_run
        assert await _wait(pilot, lambda: run.lines)
        assert "fetching AAA" in str(app.query_one("#status").render())
        await pilot.press("escape")                                    # keeps running
        await pilot.pause()
        assert run.running
        await pilot.press("f")                                         # shows the running one
        await pilot.pause()
        assert isinstance(app.screen, FetchScreen) and app.fetch_run is run
        assert app.screen.fetch_run is run
        run.kill()
        assert await _wait(pilot, lambda: not run.running)
        await pilot.press("escape")
        await pilot.pause()
        app.cfg.collector_cmd = None
        monkeypatch.setattr("asset_vwr.fetch.shutil.which", lambda n: None)
        monkeypatch.setattr("asset_vwr.fetch.sys.executable", str(tmp_path / "py"))
        await pilot.press("f")
        await pilot.pause()
        assert not isinstance(app.screen, FetchScreen) and app.fetch_run is run

    _run(app, script)


def test_fetch_real_collector_updates_viewer(tmp_path, monkeypatch):
    """End to end: 'f' runs the real collector (fake provider) and the viewer re-reads."""
    src = Path(__file__).resolve().parents[1] / "src"
    monkeypatch.setenv("PYTHONPATH", os.pathsep.join([str(TESTS), str(src)]))
    p = _write_cfg(tmp_path, collector_cmd=[sys.executable, "-m", "asset_vwr.collector"])
    app = AssetVwrApp(load_config(p))

    async def script(pilot):
        assert app.cache is None                                       # no cache yet
        await pilot.press("f")
        await pilot.pause()
        run = app.fetch_run
        assert await _wait(pilot, lambda: not run.running, n=400), run.lines
        assert run.ok, run.lines
        assert await _wait(pilot, lambda: app.cache is not None and app.stats.get(0)
                           and app.stats[0].price is not None)
        assert any("fake AAA 1d" in ln for ln in run.lines)
        assert app.stats[1].price is None                              # only AAA fetched

    _run(app, script)


# ------------------------------------------------------------ 0.5.1 footer clicks (D-053)
def _footer_key(app, description):
    from textual.widgets._footer import FooterKey
    for k in app.screen.query(FooterKey):
        if k.description == description:
            return k
    raise AssertionError(f"no footer hint {description!r}")


def test_footer_click_scope_cycles_with_wrap(tmp_path):
    p = _write_cfg(tmp_path)
    cfg = load_config(p)
    collector.run(cfg)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        assert app.scope == "1D"
        await pilot.click(_footer_key(app, "Scope"))
        await pilot.pause()
        assert app.scope == "5D"
        await pilot.press("minus")                                    # keys unchanged
        await pilot.pause()
        assert app.scope == "1D"
        await pilot.press(*["plus"] * 10)                              # keys stop at MAX
        await pilot.pause()
        assert app.scope == "MAX"
        await pilot.click(_footer_key(app, "Scope"))                   # click wraps
        await pilot.pause()
        assert app.scope == "1D"
        # palette hint is back at the right (D-053), all hints fit at 140 columns
        from textual.widgets._footer import FooterKey
        keys = list(app.screen.query(FooterKey))
        assert "-command-palette" in keys[-1].classes
        right = max(k.region.right for k in keys)
        assert right <= 140 and _footer_key(app, "Info").region.width > 0
        assert _footer_key(app, "Info").region.right <= keys[-1].region.x

    _run(app, script)


def test_footer_click_fetch_menu(tmp_path):
    from asset_vwr.ui.dialogs import FetchMenuScreen
    p = _write_cfg(tmp_path, collector_cmd=[sys.executable, "-c", ECHO])
    cfg = load_config(p)
    app = AssetVwrApp(cfg)

    async def script(pilot):
        await pilot.click(_footer_key(app, "Fetch (all)"))
        await pilot.pause()
        assert isinstance(app.screen, FetchMenuScreen)
        await pilot.click("#fmenu-cancel")
        await pilot.pause()
        assert not isinstance(app.screen, FetchMenuScreen) and app.fetch_run is None
        await pilot.click(_footer_key(app, "Fetch (all)"))
        await pilot.pause()
        await pilot.click("#fmenu-selected")
        await pilot.pause()
        assert isinstance(app.screen, FetchScreen)
        run = app.fetch_run
        assert await _wait(pilot, lambda: not run.running)
        assert run.args[-2:] == ["-a", "AAA"] and run.ok
        await pilot.press("escape")
        await pilot.pause()
        await pilot.click(_footer_key(app, "Fetch (all)"))
        await pilot.pause()
        await pilot.click("#fmenu-all")                                # no second y/n
        await pilot.pause()
        assert isinstance(app.screen, FetchScreen)
        run = app.fetch_run
        assert await _wait(pilot, lambda: not run.running)
        assert "-a" not in run.args and run.ok
        await pilot.press("escape")
        await pilot.pause()
        await pilot.click(_footer_key(app, "Fetch (all)"))             # keys in the pop-up
        await pilot.pause()
        await pilot.press("escape")
        await pilot.pause()
        assert not isinstance(app.screen, FetchMenuScreen)
        await pilot.press("f")                                         # f / F keys unchanged
        await pilot.pause()
        assert isinstance(app.screen, FetchScreen)
        assert await _wait(pilot, lambda: not app.fetch_run.running)
        await pilot.press("escape")
        await pilot.pause()
        await pilot.press("F")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)

    _run(app, script)
