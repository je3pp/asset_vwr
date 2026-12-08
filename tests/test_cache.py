from asset_vwr.cache import Cache
from asset_vwr.models import Bar, Quote


def test_roundtrip_and_upsert(tmp_path):
    path = tmp_path / "c.sqlite"
    assert Cache.open_ro(path) is None          # viewer never creates the db
    c = Cache.open_rw(path)
    c.upsert_bars("p", [Bar("X", "1d", t, 1, 2, 0.5, 1.5, 10) for t in (100, 200, 300)])
    c.upsert_bars("p", [Bar("X", "1d", 300, 1, 2, 0.5, 9.9, 10)])   # replace same ts
    assert c.last_ts("p", "X", "1d") == 300
    assert [b.close for b in c.bars("p", "X", "1d")] == [1.5, 1.5, 9.9]
    assert c.bar_before("p", "X", "1d", 300).ts == 200
    assert c.bars("p", "X", "5m") == []
    c.upsert_quote("p", Quote("X", price=3.0, currency="EUR"))
    c.log_fetch("r1", "p", "X", "1d", 0, "ok", 3)
    c.log_fetch("r1", "p", "Y", "1d", 0, "error", 0, "boom")
    c.close()

    ro = Cache.open_ro(path)
    assert ro.quote("p", "X").currency == "EUR"
    assert ro.conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    s = ro.provider_status("p")
    assert (s.ok, s.errors) == (1, 1) and "boom" in s.last_error
    assert ro.provider_status("other").last_run is None


def test_open_ro_odd_path_characters(tmp_path):
    """open_ro builds the file: URI with Path.as_uri() (D-027): '%', '#', '?' and spaces
    in the path must not break it (a hand-built f"file:{path}" did)."""
    from asset_vwr.cache import Cache
    d = tmp_path / "odd 100% #1 ?x"
    path = d / "cache.sqlite"
    Cache.open_rw(path).close()
    ro = Cache.open_ro(path)
    assert ro is not None
    assert ro.conn.execute("SELECT value FROM meta WHERE key='schema_version'").fetchone()
    ro.close()
