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


def _multi(tmp_path, **prov):
    return parse_config({
        "general": {"cache_path": str(tmp_path / "c.sqlite")},
        "providers": {"fake": {"type": "fakeprov:FakeProvider"},
                      "fake2": dict({"type": "fakeprov:FakeProvider"}, **prov)},
        "assets": [{"symbol": "BTC", "provider": "fake"},
                   {"symbol": "AAA", "provider": "fake"},
                   {"symbol": "BTC", "provider": "fake2"},
                   {"symbol": "ZZZ", "provider": "fake2"}],
    })


def test_partial_asset(tmp_path):
    cfg = _multi(tmp_path)
    fakeprov.CALLS.clear()
    assert collector.run(cfg, assets=["btc"]) == 0            # case-insensitive, both providers
    assert [c[:2] for c in fakeprov.CALLS] == [("BTC", "1d"), ("BTC", "5m")] * 2
    c = Cache.open_ro(cfg.cache_path)
    assert c.last_ts("fake", "AAA", "1d") is None              # nothing else touched
    st = c.provider_status("fake")
    assert st.symbols == 1 and st.ok == 2                      # partial: 1 of 2 assets


def test_partial_provider_and_asset(tmp_path):
    cfg = _multi(tmp_path)
    fakeprov.CALLS.clear()
    assert collector.run(cfg, only=["fake2"], assets=["BTC"]) == 0     # AND
    assert [c[:2] for c in fakeprov.CALLS] == [("BTC", "1d"), ("BTC", "5m")]
    c = Cache.open_ro(cfg.cache_path)
    assert c.last_ts("fake", "BTC", "1d") is None and c.last_ts("fake2", "BTC", "1d")
    fakeprov.CALLS.clear()
    collector.run(cfg, only=["fake2"], assets=["BTC"], full=True)    # --full with -a
    assert all(call[2] is None for call in fakeprov.CALLS) and len(fakeprov.CALLS) == 2


def test_partial_disabled_provider(tmp_path, caplog):
    cfg = _multi(tmp_path, enabled=False)
    fakeprov.CALLS.clear()
    assert collector.run(cfg, assets=["ZZZ"]) == 0
    assert fakeprov.CALLS == [] and "disabled" in caplog.text


def test_main_selection_errors(tmp_path, cfg):
    p = tmp_path / "config.toml"
    p.write_text(f'[general]\ncache_path = "{cfg.cache_path}"\n'
                 '[providers.fake]\ntype = "fakeprov:FakeProvider"\n'
                 '[providers.other]\ntype = "fakeprov:FakeProvider"\n'
                 '[[assets]]\nsymbol = "AAA"\nprovider = "fake"\n')
    fakeprov.CALLS.clear()
    assert collector.main(["-c", str(p), "-q", "-a", "aaa"]) == 0
    assert [c[0] for c in fakeprov.CALLS] == ["AAA", "AAA"]
    assert collector.main(["-c", str(p), "-q", "-a", "NOPE"]) == 2         # unknown asset
    assert collector.main(["-c", str(p), "-q", "-p", "nope"]) == 2         # unknown provider
    assert collector.main(["-c", str(p), "-q", "-p", "other", "-a", "AAA"]) == 2   # no match
    assert collector.main(["-c", str(p), "-q", "-p", "fake", "-a", "AAA"]) == 0


def test_run_lock_skips_when_held(tmp_path, cfg, caplog):
    """Unix: a second run while the lock is held exits 0 with a warning (D-002)."""
    if collector.fcntl is None:
        import pytest
        pytest.skip("no fcntl on this platform")
    p = tmp_path / "config.toml"
    p.write_text(f'[general]\ncache_path = "{cfg.cache_path}"\n'
                 '[providers.fake]\ntype = "fakeprov:FakeProvider"\n'
                 '[[assets]]\nsymbol = "AAA"\n')
    with collector.run_lock(cfg.cache_path.with_suffix(".lock")) as locked:
        assert locked
        fakeprov.CALLS.clear()
        assert collector.main(["-c", str(p)]) == 0
        assert fakeprov.CALLS == [] and "another collector run is active" in caplog.text


def test_no_fcntl_runs_without_lock(tmp_path, cfg, caplog, monkeypatch):
    """Windows (no fcntl): no lock, a note with -v, the run itself works (D-027)."""
    import logging
    monkeypatch.setattr(collector, "fcntl", None)
    p = tmp_path / "config.toml"
    p.write_text(f'[general]\ncache_path = "{cfg.cache_path}"\n'
                 '[providers.fake]\ntype = "fakeprov:FakeProvider"\n'
                 '[[assets]]\nsymbol = "AAA"\n')
    caplog.set_level(logging.INFO, logger="asset_vwr.collect")
    with collector.run_lock(cfg.cache_path.with_suffix(".lock")) as locked:
        assert locked                                  # nothing prevents a second run
        assert collector.main(["-c", str(p), "-v"]) == 0
    assert "file locking not available" in caplog.text
    assert not cfg.cache_path.with_suffix(".lock").exists()
    c = Cache.open_ro(cfg.cache_path)
    assert len(c.bars("fake", "AAA", "1d")) == 41
