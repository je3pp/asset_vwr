# Decision log

Format per entry: **Context → Options → Decision → Consequences.**
Status is `accepted` unless noted. Decisions marked *(owner)* were made explicitly
by the project owner during planning (2026-12-05); others are implementation
choices made by the implementing agent within those constraints.

---

## D-001 Product scope *(owner)*

* **Context:** Users who work mostly in the terminal want to check assets without a browser.
* **Decision:** A terminal "asset watch" app in Python. Asset classes: stocks,
  ETFs, crypto. FX "maybe later". Keep it simple.
* **Consequences:** `Asset.type` ∈ {stock, etf, crypto, fx}; `fx` accepted but untested.

## D-002 Collector: separate, one-shot, sequential *(owner)*

* **Context:** Keep provider queries low; allow refresh independently of the UI; cron-able.
* **Options:** (a) UI fetches on demand, (b) long-running daemon, (c) one-shot command run by cron.
* **Decision:** (c). `asset_vwr-collect` runs **all configured providers sequentially**
  (config order), each fetching its assets and intervals, then exits.
  A daemon mode may come later.
* **Consequences:** Freshness = cron interval. `flock` on `cache.lock` prevents
  overlapping runs (a second run exits 0 with a warning). Per-fetch failures are
  logged to `fetch_log` and do not abort the run; exit code 1 if any failed,
  2 on config errors.

## D-003 The viewer never fetches *(owner: "for now")*

* **Decision:** The UI only reads the cache. "Refresh" (`r`) and "real-time"
  (`t`) re-read the cache; real-time does so every `ui.realtime_interval` seconds.
* **Consequences:** `ui/` and `analytics.py` don't import providers. The cache is
  opened with SQLite `mode=ro`; if it does not exist the UI shows a hint instead
  of creating it. The status bar shows data age so stale data is visible.
  If on-demand fetching is wanted later, add it as an explicit key that shells out
  to / calls the collector — keep the read path separate.

## D-004 Cache: SQLite in WAL mode *(owner: SQLite; WAL: agent)*

* **Context:** Collector writes while the viewer reads.
* **Decision:** One SQLite file (`~/.cache/asset_vwr/cache.sqlite`), WAL journal,
  `synchronous=NORMAL`. Tables: `bars`, `quotes`, `fetch_log`, `meta`.
  `bars` PK `(provider, symbol, interval, ts)` `WITHOUT ROWID`, `INSERT OR REPLACE`.
* **Consequences:** Readers don't block the writer. The DB must be on a local
  filesystem (WAL doesn't work on network filesystems such as NFS).
  Keyed by provider so two providers can carry the same symbol.

## D-005 Pluggable providers via a tiny interface *(owner: pluggable, simple data model)*

* **Options:** entry-points plugin system; abstract base class + registry; duck-typed functions.
* **Decision:** `Provider` base class with `fetch_bars(asset, interval, start) -> list[Bar]`
  and optional `fetch_quote(asset) -> Quote`. Config `type` is a key in
  `providers.REGISTRY` or a `"module:Class"` import path (out-of-tree plugins,
  no packaging ceremony). Modules are imported lazily.
* **Consequences:** Adding a provider = one module + one registry line. A future
  "web scraper" provider fits the same shape (`type = "scraper"`). The collector
  owns incremental logic (start = last cached ts − overlap), so providers stay
  stateless and simple.

## D-006 Cache accumulates, no pruning *(owner)*

* **Decision:** Nothing is deleted. Overlapping re-fetches replace rows.
* **Consequences:** DB grows slowly (≈ 80 bytes/bar; 5-min bars for one symbol
  ≈ 30k rows/year for an exchange, ≈ 105k/year for crypto). Fine for watch-lists.
  Intraday history becomes longer than Yahoo's own limit over time.

## D-007 Python 3.9 baseline, Textual, venv, .pyz documented *(owner + agent findings)*

* **Context:** Must run on RHEL 9 (default Python 3.9); nice on RHEL 8 and Ubuntu 24.04+.
  RHEL 8 ships 3.6 by default but offers `python39`, `python3.11`, `python3.12`
  ([RHEL 8 docs](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/8/html/configuring_basic_system_settings/installing-and-using-dynamic-programming-languages_configuring-basic-system-settings));
  RHEL 9 defaults to 3.9 with 3.11/3.12 available
  ([RHEL 9 docs](https://docs.redhat.com/en/documentation/red_hat_enterprise_linux/9/html-single/installing_and_using_dynamic_programming_languages/index)).
* **Decision:** `requires-python >= 3.9`. TOML config kept; `tomllib` on 3.11+,
  `tomli` fallback below (owner asked whether 3.9 is possible with TOML — yes).
  UI: Textual + textual-plotext (owner). All external libs installed in a venv;
  setup documented in README. `.pyz` is **documentation only** (owner): README
  explains how to build it with `pip --target` + `zipapp`.
* **Verified versions (2026-12-05, pip resolution):**
  * textual 8.2.x: `>=3.9`. textual-plotext 1.0.1 requires `plotext<6` → pin `plotext>=5.2.8,<6`.
  * yfinance 1.8 needs `curl_cffi>=0.17` which needs Python ≥ 3.10; on 3.9 pip resolves
    **yfinance 1.2.0** + pandas 2.3 + numpy 2.0.2. Lower bound `yfinance>=1.2` keeps both working.
  * Tested: full test suite on CPython 3.9.25 and 3.12; live collection on 3.9.
* **.pyz consequences:** zipimport can't load `.so`. Viewer deps are pure Python →
  portable viewer. yfinance needs pandas/numpy → collector in the pyz needs an
  interpreter with yfinance installed (`.venv/bin/python asset_vwr.pyz collect`).
  `tomli` publishes mypyc-compiled wheels → build with `--no-binary tomli`.
  Textual CSS is inline in `ui/app.py` and the example config is read via
  `pkgutil.get_data`, both zip-safe.
* **Alternatives considered:** curses (stdlib, zero deps, but hand-drawn charts
  and layout); shiv/pex (can ship compiled deps by extracting to disk) — not
  needed now, possible later for a self-contained collector.

## D-008 First provider: Yahoo via yfinance *(owner)*

* **Context:** Free, no API key, covers European listings (.VI, .DE), US, ETFs, crypto.
* **Caveats:** Unofficial client of Yahoo web endpoints; no SLA; may break or be
  rate-limited (`YFRateLimitError`); intended for personal/research use.
  Intraday look-back is limited (1m ≈ 7 d, 5m ≈ 60 d, 1h ≈ 730 d) — `start` is clamped.
* **Implementation:** `Ticker.history(interval, start, auto_adjust=True, raise_errors=True)`.
  Quote metadata (price, currency, name, exchange) is taken from
  `get_history_metadata()` of the same request — no extra calls.
  `request_delay` (default 0.5 s) between requests. yfinance's tz cache is
  redirected to `~/.cache/asset_vwr/yfinance`.
* **Metadata types differ by yfinance version** (found 2026-12-05 by the owner):
  `regularMarketTime` is an int in yfinance 1.2 (Python 3.9) but a tz-aware
  pandas `Timestamp` in yfinance 1.8 (Python ≥ 3.10). `_epoch()` normalises
  int/float/datetime/Timestamp. Lesson: test live collection on 3.9 **and** a
  current Python, since pip resolves different yfinance versions.
* **Defaults:** intervals `["1d", "5m"]`; backfill 3650 days daily, 59 days 5m.
  Incremental overlap: 5 days for daily (updates the forming bar and recent
  corrections), 1 hour for intraday. `--full` re-fetches everything (after splits).

## D-009 Time handling

* **Decision:** Store UTC epoch seconds. Daily bars are stored at 00:00 UTC of
  the **exchange-local trading date** (not the exchange's local midnight), so a
  daily bar's date never shifts with the viewer's time zone. Intraday bars are
  real instants and displayed in local time.
* **Consequences:** "1D"/"5D" chart for stocks/ETFs = last 1/5 **sessions**
  (grouped by UTC date, avoids overnight gaps); crypto uses a rolling 24h/5×24h
  window. Grouping by UTC date is correct for European, US and Asian sessions;
  an exchange whose session crosses 00:00 UTC would be split (none in scope).

## D-010 Paths and config *(owner: TOML; agent: XDG)*

* **Decision:** `~/.config/asset_vwr/config.toml` (or `-c`, `$ASSET_VWR_CONFIG`),
  cache `~/.cache/asset_vwr/cache.sqlite` (or `[general] cache_path`), XDG env
  vars honoured. `asset_vwr --init` writes the example config, never overwrites.
* Config holds assets, providers (with `intervals` and free-form `options`) and UI defaults.
  Validation errors are reported with exit code 2.

## D-011 UI layout and interaction *(owner)*

* **Decision:** Two panes. Narrow pane: asset list (key navigation) + "Setup",
  a read-only representation of what is configured (providers, intervals,
  asset types, paths) plus last collector run status per provider.
  Wide **detail pane, right by default** (`ui.detail_pane = "left"` swaps).
  Detail toggles between **table** and **chart** (`Tab`/`v`).
* *Superseded in part by D-014 (one shared scope instead of separate period/horizon).*
* **Table** *(owner: "good overview", togglable scope = period)*: overview of
  all assets for the selected period (Price, Chg %, High, Low, Volume, data age)
  plus a per-period breakdown (1D/1W/1M/YTD/1Y) of the selected asset.
  Period cycles with `+`/`-`/`p`.
* **Chart:** close-price line (braille markers), green/red by horizon change;
  `+`/`-` widen/narrow horizon 1D → 5D → 1M → 6M → 1Y → 5Y → MAX. Index-based
  x-axis with date labels (no gaps for nights/weekends). Candlesticks + volume
  are backlog.
* **Keys:** ↑↓/jk, Tab/v, +/-, p, r, t, q. `Tab` is bound with priority, so it
  does not move focus (only the list is focusable).
* **Period semantics:** 1D = vs previous daily close; others = vs last daily
  close before the window start (calendar: 7/30/365 days, YTD from Jan 1 UTC).
  High/Low include the current price. Volume = sum of daily volumes in the window.
  Current price = freshest of quote / latest intraday / latest daily close.

## D-012 Testing *(agent)*

* pytest; no network. `tests/fakeprov.py` is a provider loaded via
  `"fakeprov:FakeProvider"` — also proves the out-of-tree plugin path works.
  UI tests use `App.run_test()` inside `asyncio.run` (no pytest-asyncio dependency).
  yfinance tests only exercise DataFrame conversion and start clamping.

## D-013 Licence *(owner)*

* BSD 3-Clause. Dependency licences: textual (MIT), textual-plotext (MIT),
  plotext (MIT), tomli (MIT), yfinance (Apache-2.0), pandas/numpy (BSD) — all compatible.

## D-014 One shared time scope *(owner: scope must show on the left; agent: merge)* — 0.2.0

* **Context:** 0.1.0 had a table period (1D/1W/1M/YTD/1Y) and a separate chart
  horizon (1D/5D/1M/6M/1Y/5Y/MAX); the list always showed 1D. The owner wanted
  `+`/`-` to be reflected in the left list.
* **Decision:** One scope `1D 5D 1M YTD 6M 1Y 5Y MAX` (`analytics.SCOPES`) used by
  the list %, the overview table, the per-scope table and the chart. `+`/`-` clamp
  at the ends (no wrap). Switching table ↔ chart keeps the scope. The list title
  shows it. The chart title shows the same % as list/table (computed vs the
  reference close before the window, not first-to-last point).
* **Semantics:** 1D = vs previous daily close. 5D = last 5 daily bars (sessions;
  for crypto 5 days). 1M/6M/1Y/5Y = calendar days back from now (30/182/365/1826).
  YTD = since Jan 1 UTC. MAX = whole cache, ref = first bar's open.
* **Config:** `[ui] default_scope`; legacy `default_period` / `default_horizon` are still read.
  The `p` key was dropped.

## D-015 Long lists, setup panel, paths *(owner + agent)* — 0.2.0

* List: `PgUp`/`PgDn`/`Home`/`End` move the selection (Textual's ListView only
  scrolls on those keys, so `ui.app.AssetList` overrides them). `/` opens a filter
  (substring on symbol, configured name, provider name); `Enter` returns to the
  list, `Esc` clears. The overview table shows only filtered assets.
  `Tab` is a priority binding, so `check_action` disables it while the filter has
  focus; `v` is a normal binding so it can be typed in the filter.
* Setup panel: no config/cache paths (owner: takes too much space); it sits in a
  `VerticalScroll` (max 40 % of the pane). Paths: `asset_vwr --paths`.
* Command palette (`Ctrl+P`, Textual built-in) kept.
* Collector: **any** exception from provider creation, `fetch_bars` or
  `fetch_quote` is logged to `fetch_log` and the run continues (0.1.0 only caught
  `ProviderError`, so the yfinance 1.8 Timestamp bug would have aborted the run).
  Quote failures are logged with `interval = 'quote'`.

---

## Backlog (not decided)
* Move Setup information away from left pane, maybe make it a separate info window, opened with a key ("i"?).
* Change sort order of assets (left pane) by key ("s"?): alphabetical, no sort (as defined in config file), best , worst performers.
* Collector: option to run only one provider, or only one specific asset.
* Rethink usage of top bar, it wastes screen real estate.
* Rethink keybindings, avoid conflicts with palette (currently cannot focus a pane to maximize). Maybe use "space" instead of tab for switching chart/table view, use "tab" to focus left or right pane?
* Web-scraper provider (`providers/scraper.py`) — planned by owner.
* FX assets (type exists).
* Candlestick chart + volume panel; overlays (SMA/EMA).
* Collector daemon mode / systemd timer example.
* UI-triggered fetch (would revisit D-003).
* Normalised multi-asset comparison chart.
* Portfolio quantities / value (would need config schema extension).
