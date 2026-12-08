"""SQLite cache shared by collector (writer) and viewer (reader).

* WAL mode so the viewer can read while the collector writes (D-004).
* Data accumulates; nothing is pruned (D-006).
* The viewer opens the database read-only and never creates it (D-003).
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional

from .models import Bar, Quote

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT
);
CREATE TABLE IF NOT EXISTS bars (
    provider TEXT    NOT NULL,
    symbol   TEXT    NOT NULL,
    interval TEXT    NOT NULL,
    ts       INTEGER NOT NULL,          -- UTC epoch seconds
    open     REAL,
    high     REAL,
    low      REAL,
    close    REAL    NOT NULL,
    volume   REAL,
    PRIMARY KEY (provider, symbol, interval, ts)
) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS quotes (
    provider    TEXT NOT NULL,
    symbol      TEXT NOT NULL,
    price       REAL,
    market_time INTEGER,
    currency    TEXT,
    name        TEXT,
    exchange    TEXT,
    updated_at  INTEGER NOT NULL,
    PRIMARY KEY (provider, symbol)
);
CREATE TABLE IF NOT EXISTS fetch_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id      TEXT    NOT NULL,
    provider    TEXT    NOT NULL,
    symbol      TEXT,
    interval    TEXT,
    started_at  INTEGER NOT NULL,
    finished_at INTEGER NOT NULL,
    status      TEXT    NOT NULL,       -- 'ok' | 'error'
    rows        INTEGER NOT NULL DEFAULT 0,
    message     TEXT
);
CREATE INDEX IF NOT EXISTS fetch_log_provider ON fetch_log (provider, finished_at);
"""


@dataclass
class ProviderStatus:
    provider: str
    last_run: Optional[int]
    ok: int
    errors: int
    last_error: str
    symbols: int = 0        # distinct assets touched by that run (< configured = partial run, D-020)


class Cache:
    def __init__(self, conn: sqlite3.Connection, readonly: bool):
        self.conn = conn
        self.readonly = readonly

    # ------------------------------------------------------------------ open
    @classmethod
    def open_rw(cls, path: Path) -> "Cache":
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(path), timeout=30)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        conn.executescript(SCHEMA)
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES ('schema_version', ?)",
            (str(SCHEMA_VERSION),),
        )
        conn.commit()
        return cls(conn, readonly=False)

    @classmethod
    def open_ro(cls, path: Path) -> Optional["Cache"]:
        """Open read-only. Returns None if the cache does not exist yet."""
        if not path.exists():
            return None
        # as_uri(): percent-encodes '%', '#', '?' and spaces and gives file:///C:/... on
        # Windows; a hand-built f"file:{path}" breaks on those (D-027).
        uri = Path(path).absolute().as_uri() + "?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=5)
        conn.execute("PRAGMA busy_timeout=5000")
        return cls(conn, readonly=True)

    def close(self) -> None:
        self.conn.close()

    # ---------------------------------------------------------------- writes
    def upsert_bars(self, provider: str, bars: Iterable[Bar]) -> int:
        rows = [
            (provider, b.symbol, b.interval, int(b.ts), b.open, b.high, b.low, b.close, b.volume)
            for b in bars
        ]
        with self.conn:
            self.conn.executemany(
                "INSERT OR REPLACE INTO bars VALUES (?,?,?,?,?,?,?,?,?)", rows
            )
        return len(rows)

    def upsert_quote(self, provider: str, q: Quote) -> None:
        with self.conn:
            self.conn.execute(
                "INSERT OR REPLACE INTO quotes VALUES (?,?,?,?,?,?,?,?)",
                (provider, q.symbol, q.price, q.market_time, q.currency, q.name,
                 q.exchange, int(time.time())),
            )

    def log_fetch(self, run_id: str, provider: str, symbol: Optional[str], interval: Optional[str],
                  started_at: float, status: str, rows: int = 0, message: str = "") -> None:
        with self.conn:
            self.conn.execute(
                "INSERT INTO fetch_log(run_id, provider, symbol, interval, started_at, finished_at,"
                " status, rows, message) VALUES (?,?,?,?,?,?,?,?,?)",
                (run_id, provider, symbol, interval, int(started_at), int(time.time()),
                 status, rows, message[:500]),
            )

    # ----------------------------------------------------------------- reads
    def last_ts(self, provider: str, symbol: str, interval: str) -> Optional[int]:
        row = self.conn.execute(
            "SELECT MAX(ts) FROM bars WHERE provider=? AND symbol=? AND interval=?",
            (provider, symbol, interval),
        ).fetchone()
        return row[0] if row and row[0] is not None else None

    def bars(self, provider: str, symbol: str, interval: str,
             since: Optional[int] = None, until: Optional[int] = None) -> List[Bar]:
        sql = ("SELECT symbol, interval, ts, open, high, low, close, volume FROM bars "
               "WHERE provider=? AND symbol=? AND interval=?")
        args: list = [provider, symbol, interval]
        if since is not None:
            sql += " AND ts>=?"
            args.append(since)
        if until is not None:
            sql += " AND ts<?"
            args.append(until)
        sql += " ORDER BY ts"
        return [Bar(*r) for r in self.conn.execute(sql, args)]

    def bar_before(self, provider: str, symbol: str, interval: str, ts: int) -> Optional[Bar]:
        r = self.conn.execute(
            "SELECT symbol, interval, ts, open, high, low, close, volume FROM bars "
            "WHERE provider=? AND symbol=? AND interval=? AND ts<? ORDER BY ts DESC LIMIT 1",
            (provider, symbol, interval, ts),
        ).fetchone()
        return Bar(*r) if r else None

    def latest_bar(self, provider: str, symbol: str, interval: str) -> Optional[Bar]:
        r = self.conn.execute(
            "SELECT symbol, interval, ts, open, high, low, close, volume FROM bars "
            "WHERE provider=? AND symbol=? AND interval=? ORDER BY ts DESC LIMIT 1",
            (provider, symbol, interval),
        ).fetchone()
        return Bar(*r) if r else None

    def quote(self, provider: str, symbol: str) -> Optional[Quote]:
        r = self.conn.execute(
            "SELECT symbol, price, market_time, currency, name, exchange FROM quotes "
            "WHERE provider=? AND symbol=?",
            (provider, symbol),
        ).fetchone()
        return Quote(*[(v if v is not None else d) for v, d in
                       zip(r, (None, None, None, "", "", ""))]) if r else None

    def quote_updated_at(self, provider: str, symbol: str) -> Optional[int]:
        r = self.conn.execute(
            "SELECT updated_at FROM quotes WHERE provider=? AND symbol=?", (provider, symbol)
        ).fetchone()
        return r[0] if r else None

    def provider_status(self, provider: str) -> ProviderStatus:
        """Summary of the most recent collector run for ``provider``."""
        r = self.conn.execute(
            "SELECT run_id, MAX(finished_at) FROM fetch_log WHERE provider=?", (provider,)
        ).fetchone()
        if not r or r[0] is None:
            return ProviderStatus(provider, None, 0, 0, "")
        run_id, last = r
        ok, err, nsym = self.conn.execute(
            "SELECT SUM(status='ok'), SUM(status='error'), COUNT(DISTINCT symbol) "
            "FROM fetch_log WHERE provider=? AND run_id=?",
            (provider, run_id),
        ).fetchone()
        e = self.conn.execute(
            "SELECT COALESCE(symbol,'') || ' ' || COALESCE(interval,'') || ': ' || COALESCE(message,'') "
            "FROM fetch_log WHERE provider=? AND run_id=? AND status='error' ORDER BY id DESC LIMIT 1",
            (provider, run_id),
        ).fetchone()
        return ProviderStatus(provider, last, ok or 0, err or 0, e[0] if e else "", nsym or 0)
