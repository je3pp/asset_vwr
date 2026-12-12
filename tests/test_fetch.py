"""fetch.py: finding and starting the collector from the viewer (D-046). No network."""
import asyncio
import sys
from pathlib import Path

import pytest

from asset_vwr import fetch
from asset_vwr.config import ConfigError, parse_collector_cmd


def test_find_collector_order(tmp_path):
    assert fetch.find_collector(["x", "y"]) == ["x", "y"]                 # config wins
    exe = tmp_path / "bin" / "python"
    exe.parent.mkdir()
    exe.write_text("")
    assert fetch.find_collector(None, str(exe), which=lambda n: None) is None
    assert fetch.find_collector(None, str(exe), which=lambda n: "/usr/bin/" + n) == [
        "/usr/bin/asset_vwr-collect"]
    sib = exe.parent / "asset_vwr-collect.exe"                            # Windows venv
    sib.write_text("")
    assert fetch.find_collector(None, str(exe), which=lambda n: None) == [str(sib)]
    sib2 = exe.parent / "asset_vwr-collect"
    sib2.write_text("")
    assert fetch.find_collector(None, str(exe), which=lambda n: "/x") == [str(sib2)]


def test_collector_args():
    assert fetch.collector_args(["c"], Path("/cfg.toml"), ["A", "B"]) == [
        "c", "-c", str(Path("/cfg.toml")), "-v", "-a", "A", "-a", "B"]
    assert fetch.collector_args(["c"], None, None) == ["c", "-v"]


def test_result_text():
    assert fetch.result_text(0, []) == "finished: ok"
    assert "skipped" in fetch.result_text(0, ["... another collector run is active (x)"])
    assert "exit 1" in fetch.result_text(1, [])
    assert "config error" in fetch.result_text(2, [])
    assert "could not start" in fetch.result_text(None, [])


def test_parse_collector_cmd():
    assert parse_collector_cmd(None) is None
    assert parse_collector_cmd(["python3", "/a b/x.pyz", "collect"]) == [
        "python3", "/a b/x.pyz", "collect"]
    assert parse_collector_cmd('python3 "/a b/x.pyz" collect') == ["python3", "/a b/x.pyz",
                                                                    "collect"]
    for bad in ("", [], [1], 5, ["  "]):
        with pytest.raises(ConfigError):
            parse_collector_cmd(bad)


def test_fetch_run_streams_output_and_exit_code():
    code = "import sys; print('line1'); print('err', file=sys.stderr); sys.exit(1)"
    run = fetch.FetchRun([sys.executable, "-c", code], "X")
    got = []
    run.listener = got.append
    rc = asyncio.run(run.run())
    assert rc == 1 and not run.running and not run.ok
    assert run.lines == got and "line1" in got and "err" in got
    assert "exit 1" in run.result


def test_fetch_run_cannot_start(tmp_path):
    run = fetch.FetchRun([str(tmp_path / "missing-collector")], "X")
    assert asyncio.run(run.run()) is None
    assert "cannot start" in run.lines[0] and "could not start" in run.result
