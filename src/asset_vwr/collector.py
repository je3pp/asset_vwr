"""One-shot collector: fetch all configured providers sequentially into the cache.

Designed for cron (D-002). Exit codes: 0 ok (or skipped: another run active),
1 at least one fetch failed, 2 configuration / setup error (also: unknown -p / -a name).
Partial runs (D-020): ``-p NAME`` limits to providers, ``-a SYMBOL`` to assets (config
symbol, case-insensitive); both given = both must match.
Overlapping runs are prevented with ``fcntl.flock`` on Unix. Windows has no ``fcntl``;
there the collector runs without a lock (D-027).
"""
from __future__ import annotations

import argparse
import contextlib
import logging
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
from typing import Iterator, List, Optional

try:
    import fcntl
except ImportError:   # Windows: no fcntl, run without a lock (D-027)
    fcntl = None  # type: ignore[assignment]

from . import __version__
from .cache import Cache
from .config import Config, ConfigError, load_config
from .models import DAILY
from .providers import ProviderError, create_provider

log = logging.getLogger("asset_vwr.collect")

# Re-fetch a little before the last stored bar so the still-forming bar
# (today's daily bar, the current intraday bar) gets updated.
OVERLAP = {DAILY: timedelta(days=5)}
DEFAULT_OVERLAP = timedelta(hours=1)


def _err(exc: BaseException) -> str:
    """ProviderError messages as-is; anything else prefixed with its type (likely a bug)."""
    return str(exc) if isinstance(exc, ProviderError) else f"{type(exc).__name__}: {exc}"


@contextlib.contextmanager
def run_lock(lock_path) -> Iterator[bool]:
    """Hold an exclusive, non-blocking lock on ``lock_path`` while the block runs.

    Yields True if the lock is held (or locking is unavailable), False if another run
    holds it. Without ``fcntl`` (Windows) no lock is taken: overlapping runs are not
    prevented; the data stays consistent (upserts, SQLite busy timeout), see D-027.
    """
    if fcntl is None:
        # INFO, not DEBUG: the collector has no debug level; -v shows it (D-027)
        log.info("file locking not available on this platform (no fcntl, e.g. Windows); "
                 "overlapping collector runs are not prevented")
        yield True
        return
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    with open(lock_path, "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            yield False
            return
        yield True


def check_selection(cfg: Config, providers: Optional[List[str]] = None,
                    assets: Optional[List[str]] = None) -> None:
    """Raise ConfigError for -p / -a names that match nothing in the config (D-020)."""
    for p in providers or []:
        if p not in cfg.providers:
            raise ConfigError(f"unknown provider '{p}' (configured: {', '.join(cfg.providers)})")
    known = {a.symbol.lower() for a in cfg.assets}
    for s in assets or []:
        if s.lower() not in known:
            raise ConfigError(f"unknown asset '{s}' (configured: "
                              f"{', '.join(a.symbol for a in cfg.assets)})")
    if providers and assets:
        want = {s.lower() for s in assets}
        if not any(a.provider in providers and a.symbol.lower() in want for a in cfg.assets):
            raise ConfigError(f"no asset {', '.join(assets)} is configured for provider "
                              f"{', '.join(providers)}")


def run(cfg: Config, only: Optional[List[str]] = None, full: bool = False,
        assets: Optional[List[str]] = None) -> int:
    """Run one collection pass. Returns number of failed fetches.

    ``only``: provider names to run (None = all). ``assets``: config symbols to fetch,
    case-insensitive (None = all). A partial run touches nothing else (D-020).
    """
    want = {s.lower() for s in assets} if assets else None
    cache = Cache.open_rw(cfg.cache_path)
    run_id = uuid.uuid4().hex[:12]
    failures = 0
    try:
        for pcfg in cfg.providers.values():               # sequential, config order
            if only and pcfg.name not in only:
                continue
            todo = [a for a in cfg.assets_for(pcfg.name)
                    if want is None or a.symbol.lower() in want]
            if not todo:
                continue
            if not pcfg.enabled:
                if only or want:      # explicitly asked for, but disabled: say so
                    log.warning("provider %s is disabled (enabled = false); skipped", pcfg.name)
                continue
            t0 = time.time()
            try:
                provider = create_provider(pcfg.name, pcfg.type, pcfg.options)
            except Exception as exc:
                log.error("provider %s: %s", pcfg.name, _err(exc))
                cache.log_fetch(run_id, pcfg.name, None, None, t0, "error", 0, _err(exc))
                failures += 1
                continue
            log.info("provider %s (%s): %d assets", pcfg.name, pcfg.type, len(todo))
            try:
                for asset in todo:
                    got_bars = False
                    for interval in pcfg.intervals:
                        t0 = time.time()
                        last = None if full else cache.last_ts(pcfg.name, asset.symbol, interval)
                        start = None
                        if last is not None:
                            start = datetime.fromtimestamp(last, timezone.utc) - OVERLAP.get(
                                interval, DEFAULT_OVERLAP)
                        try:
                            bars = provider.fetch_bars(asset, interval, start)
                        except Exception as exc:   # ProviderError or a provider bug: log, go on
                            msg = _err(exc)
                            log.warning("%s %s %s: %s", pcfg.name, asset.symbol, interval, msg)
                            cache.log_fetch(run_id, pcfg.name, asset.symbol, interval, t0,
                                            "error", 0, msg)
                            failures += 1
                            continue
                        n = cache.upsert_bars(pcfg.name, bars)
                        got_bars = True
                        log.info("%s %s %s: %d bars", pcfg.name, asset.symbol, interval, n)
                        cache.log_fetch(run_id, pcfg.name, asset.symbol, interval, t0, "ok", n)
                    if got_bars:
                        t0 = time.time()
                        try:
                            q = provider.fetch_quote(asset)
                            if q:
                                cache.upsert_quote(pcfg.name, q)
                        except Exception as exc:   # a bad quote must never cost the bars
                            msg = _err(exc)
                            log.warning("%s %s quote: %s", pcfg.name, asset.symbol, msg)
                            cache.log_fetch(run_id, pcfg.name, asset.symbol, "quote", t0,
                                            "error", 0, msg)
                            failures += 1
            finally:
                provider.close()
    finally:
        cache.close()
    return failures


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(
        prog="asset_vwr-collect",
        description="Fetch data for all configured providers (sequentially) into the cache. "
                    "Run from cron.",
    )
    ap.add_argument("-c", "--config", help="config file (default: ~/.config/asset_vwr/config.toml)")
    ap.add_argument("-p", "--provider", action="append",
                    help="only run this provider (repeatable)")
    ap.add_argument("-a", "--asset", action="append", metavar="SYMBOL",
                    help="only fetch this asset, by config symbol, case-insensitive (repeatable; "
                         "combined with -p both must match)")
    ap.add_argument("--full", action="store_true",
                    help="ignore cached data and re-fetch the full backfill window")
    ap.add_argument("-v", "--verbose", action="store_true", help="log every fetch")
    ap.add_argument("-q", "--quiet", action="store_true", help="only log errors")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    args = ap.parse_args(argv)

    level = logging.ERROR if args.quiet else logging.INFO if args.verbose else logging.WARNING
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stderr)

    try:
        cfg = load_config(args.config)
        check_selection(cfg, args.provider, args.asset)
    except ConfigError as exc:
        log.error("%s", exc)
        return 2

    lock_path = cfg.cache_path.with_suffix(".lock")
    with run_lock(lock_path) as locked:
        if not locked:
            log.warning("another collector run is active (%s); skipping", lock_path)
            return 0
        failures = run(cfg, only=args.provider, full=args.full, assets=args.asset)
    if failures:
        log.error("%d fetch(es) failed; see fetch_log in %s", failures, cfg.cache_path)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
