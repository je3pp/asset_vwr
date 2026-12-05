import fakeprov

from asset_vwr import collector
from asset_vwr.cache import Cache
from asset_vwr.config import parse_config


def test_run_and_incremental(cfg):
    fakeprov.CALLS.clear()
    assert collector.run(cfg) == 0
    assert [c[:2] for c in fakeprov.CALLS] == [
        ("AAA", "1d"), ("AAA", "5m"), ("BBB", "1d"), ("BBB", "5m"), ("COIN", "1d"), ("COIN", "5m")]
    assert all(c[2] is None for c in fakeprov.CALLS)          # first run = backfill
    fakeprov.CALLS.clear()
    assert collector.run(cfg) == 0
    assert all(c[2] is not None for c in fakeprov.CALLS)      # second run = incremental
    c = Cache.open_ro(cfg.cache_path)
    assert len(c.bars("fake", "AAA", "1d")) == 41
    assert c.quote("fake", "AAA").name == "AAA Inc"


def test_failure_does_not_stop_others(tmp_path):
    cfg = parse_config({
        "general": {"cache_path": str(tmp_path / "c.sqlite")},
        "providers": {
            "bad": {"type": "no_such_type"},
            "fake": {"type": "fakeprov:FakeProvider"},
        },
        "assets": [{"symbol": "Z", "provider": "bad"},
                   {"symbol": "BROKEN", "provider": "fake"},
                   {"symbol": "OK", "provider": "fake"}],
    })
    failures = collector.run(cfg)
    assert failures == 3            # bad provider + BROKEN 1d + BROKEN 5m
    c = Cache.open_ro(cfg.cache_path)
    assert len(c.bars("fake", "OK", "1d")) == 41
    assert c.provider_status("bad").errors == 1


def test_main_exit_codes(tmp_path, cfg):
    p = tmp_path / "config.toml"
    p.write_text(f'[general]\ncache_path = "{cfg.cache_path}"\n'
                 '[providers.fake]\ntype = "fakeprov:FakeProvider"\n'
                 '[[assets]]\nsymbol = "AAA"\n')
    assert collector.main(["-c", str(p), "-q"]) == 0
    assert collector.main(["-c", str(tmp_path / "missing.toml"), "-q"]) == 2


def test_quote_error_keeps_bars_and_continues(tmp_path):
    cfg = parse_config({
        "general": {"cache_path": str(tmp_path / "c.sqlite")},
        "providers": {"fake": {"type": "fakeprov:FakeProvider"}},
        "assets": [{"symbol": "BADQUOTE"}, {"symbol": "OK"}],
    })
    assert collector.run(cfg) == 1                 # the quote failure is counted ...
    c = Cache.open_ro(cfg.cache_path)
    assert len(c.bars("fake", "BADQUOTE", "1d")) == 41   # ... but bars are stored
    assert c.quote("fake", "OK") is not None             # ... and the next asset ran
    assert "TypeError" in c.provider_status("fake").last_error
