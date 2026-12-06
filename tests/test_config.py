import pytest

from asset_vwr.cli import example_config
from asset_vwr.config import ConfigError, load_config, parse_config


def test_example_config_parses(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text(example_config())
    cfg = load_config(p)
    assert "yahoo" in cfg.providers
    assert cfg.providers["yahoo"].intraday_interval == "5m"
    assert {a.type for a in cfg.assets} == {"stock", "etf", "crypto", "fx"}
    fx = {a.symbol: a for a in cfg.assets if a.type == "fx"}
    assert sorted(fx) == ["EURCHF", "EURGBP", "EURUSD"]
    assert fx["EURUSD"].remote_symbol == "EURUSD=X" and fx["EURUSD"].currency == "USD"
    assert all(a.decimals is None for a in fx.values())
    btc = [a for a in cfg.assets if a.symbol == "BTC"][0]
    assert btc.remote_symbol == "BTC-EUR"
    assert cfg.ui.detail_pane == "right"


def test_missing_file(tmp_path):
    with pytest.raises(ConfigError):
        load_config(tmp_path / "nope.toml")


@pytest.mark.parametrize("data", [
    {"assets": []},                                                     # no providers
    {"providers": {"y": {"intervals": ["5m"]}}},                        # no 1d
    {"providers": {"y": {}}, "assets": [{"symbol": "X", "provider": "z"}]},
    {"providers": {"y": {}}, "assets": [{"symbol": "X", "type": "bond"}]},
    {"providers": {"y": {}}, "assets": [{"symbol": "X"}, {"symbol": "X"}]},
    {"providers": {"y": {}}, "ui": {"detail_pane": "top"}},
    {"providers": {"y": {}}, "assets": [{"symbol": "X", "decimals": -1}]},
    {"providers": {"y": {}}, "assets": [{"symbol": "X", "decimals": 11}]},
    {"providers": {"y": {}}, "assets": [{"symbol": "X", "decimals": "4"}]},
    {"providers": {"y": {}}, "assets": [{"symbol": "X", "decimals": True}]},
])
def test_invalid(data):
    with pytest.raises(ConfigError):
        parse_config(data)


def test_default_provider_is_first():
    cfg = parse_config({"providers": {"a": {}, "b": {}}, "assets": [{"symbol": "X"}]})
    assert cfg.assets[0].provider == "a"


def test_scope_config_and_legacy_keys():
    base = {"providers": {"y": {}}}
    assert parse_config(dict(base, ui={"default_scope": "YTD"})).ui.default_scope == "YTD"
    assert parse_config(dict(base, ui={"default_horizon": "5Y"})).ui.default_scope == "5Y"
    assert parse_config(base).ui.default_scope == "1D"
    with pytest.raises(ConfigError):
        parse_config(dict(base, ui={"default_scope": "2W"}))


def test_paths_option(tmp_path, capsys):
    from asset_vwr.cli import main
    p = tmp_path / "c.toml"
    p.write_text(f'[general]\ncache_path = "{tmp_path}/x.sqlite"\n[providers.y]\n')
    assert main(["-c", str(p), "--paths"]) == 0
    out = capsys.readouterr().out
    assert f"{p}  [exists]" in out and f"{tmp_path}/x.sqlite  [missing]" in out and "x.lock" in out


def test_sort_config():
    base = {"providers": {"y": {}}}
    assert parse_config(base).ui.default_sort == "config"
    assert parse_config(dict(base, ui={"default_sort": "worst"})).ui.default_sort == "worst"
    with pytest.raises(ConfigError):
        parse_config(dict(base, ui={"default_sort": "random"}))


def test_version_consistent():
    """__version__ and pyproject.toml must not drift apart (0.3.2)."""
    import re
    from pathlib import Path

    from asset_vwr import __version__
    text = (Path(__file__).resolve().parents[1] / "pyproject.toml").read_text()
    assert re.search(r'^version = "([^"]+)"', text, re.M).group(1) == __version__


def test_decimals_config():
    cfg = parse_config({"providers": {"y": {}},
                        "assets": [{"symbol": "USDJPY", "type": "fx", "decimals": 2},
                                   {"symbol": "X"}]})
    assert cfg.assets[0].decimals == 2 and cfg.assets[1].decimals is None


def test_copyright_matches_license():
    """D-025: the info pop-up's copyright constant equals the LICENSE line."""
    from pathlib import Path

    from asset_vwr import __copyright__, __license__
    lic = (Path(__file__).resolve().parents[1] / "LICENSE").read_text().splitlines()
    assert lic[0] == "BSD 3-Clause License" and __license__ == "BSD-3-Clause"
    assert __copyright__ in lic
    assert __copyright__ == "Copyright (c) 2026, Javor Evstatiev <javor.evstatiev@3pplus.at>"

