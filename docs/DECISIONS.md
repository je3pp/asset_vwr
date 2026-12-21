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
* **Consequences:** `Asset.type` ∈ {stock, etf, crypto, fx}; `fx` accepted but untested
  (supported since 0.3.1, see D-022).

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
* **Note (0.3.3, D-027):** on Windows there is no `fcntl`; the collector runs
  without a lock there.

## D-003 The viewer never fetches *(owner: "for now")*

* **Decision:** The UI only reads the cache. "Refresh" (`r`) and "real-time"
  (`t`) re-read the cache; real-time does so every `ui.realtime_interval` seconds.
* **Consequences:** `ui/` and `analytics.py` don't import providers. The cache is
  opened with SQLite `mode=ro`; if it does not exist the UI shows a hint instead
  of creating it. The status bar shows data age so stale data is visible.
  If on-demand fetching is wanted later, add it as an explicit key that shells out
  to / calls the collector — keep the read path separate.
* **Note (0.3.2, D-024):** the news key `n` asks the OS to open a URL in the user's
  browser. The viewer itself still makes no network request.
* **Note (0.5.0, D-046):** `f` / `F` start the collector as a separate process, as
  foreseen above. The viewer still makes no network request and opens the cache read-only.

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
* *Superseded in part by D-014 (one shared scope instead of separate period/horizon),
  D-016 (Setup moved to a pop-up), D-018 (status bar merged into the top bar) and
  D-019 (key bindings, focus).*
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

* *Superseded in part by D-016 (setup panel → pop-up, paths shown again) and
  D-019 (Tab is no longer a priority binding; `v` removed).*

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

## D-016 Setup moves to an info pop-up on `i` *(owner; details: agent defaults accepted)* — 0.3.0

* **Context:** The Setup section took space from the asset list in the narrow pane.
* **Decision:** Setup is shown in a Textual `ModalScreen` (`ui.app.InfoScreen`), opened
  with `i`, closed with `i`, `Esc` or `q` (`q` closes, it does not quit). The left
  pane now holds only the title, the filter and the asset list.
* **Content:** version, config and cache paths (now there is room; D-015 had removed
  them for space), per provider: type, on/off, asset count, intervals, last run
  (with a *partial* marker, D-020) and last error; asset count per type.
* **Snapshot:** the text is built when the pop-up opens; real-time reloads do not
  update it (reopen to refresh).
* **Consequences:** Modal screens cut the binding chain, so main-screen keys are
  inactive while it is open. `ModalScreen` is part of Textual — no new dependency;
  its CSS is inline (`.pyz`-safe, D-007).

## D-017 Sortable asset list on `s` *(owner; details: agent defaults accepted)* — 0.3.0

* **Decision:** `s` cycles `config → alpha → best → worst → config`
  (`analytics.SORT_MODES`, pure function `analytics.sort_indices`).
  * `config`: order of `[[assets]]`; `alpha`: by symbol, case-insensitive (what the
    list shows); `best`/`worst`: by Chg % of the **current scope** (the number shown
    in the list), so `+`/`-` re-sorts. Assets without data go last; ties keep
    config order. No Z–A mode.
* The selection follows the asset, not the row. Filter decides *which*, sort decides
  the *order*. The overview table uses the list order. The list title shows the mode
  (`Assets · 1M · best`; nothing for `config`).
* In best/worst mode every reload (incl. real-time) re-sorts. Rows are relabelled in
  place when the count is unchanged (no ListView rebuild, no flicker).
* **Config:** `[ui] default_sort = "config" | "alpha" | "best" | "worst"`.

## D-018 Single top bar *(owner)* — 0.3.0

* **Context:** Textual's `Header` (title + version) and a separate status line above
  the footer used two rows.
* **Decision:** One docked 1-row top bar: status on the left (`scope | RT | data age |
  read time`), `asset_vwr vX.Y.Z` on the right (`width: auto`, so the status is
  truncated first on narrow terminals). No `Header`, no bottom status line. The
  `view table|chart` item was dropped (visible anyway). No clock. The footer with key
  hints stays; `#detail-title` stays.
* **Consequences:** The panes gain at least one row. `App.TITLE`/`sub_title` are still
  set (palette, screenshots).

## D-019 Key bindings and focus *(owner)* — 0.3.0

* **Context:** `Tab` toggled table/chart as a priority binding and only the asset list
  could take focus, so palette commands that act on the focused widget (Maximize)
  could not reach the detail pane.
* **Decision:**
  * `Space` toggles table ↔ chart. `v` was removed (owner).
  * `Tab` / `Shift+Tab` are Textual's default focus keys (left ↔ right pane). No
    priority bindings remain, so keys typed into the filter reach the Input first.
  * The detail pane (`ui.app.DetailPane`) is focusable as a whole and has the focus at
    start-up (owner). Palette *Maximize* maximizes it; `Esc` restores (Textual's
    `ESCAPE_TO_MINIMIZE` handles that before the app's `Esc` = clear filter).
  * Navigation keys (`↑↓ jk PgUp PgDn Home End`) are also app-level bindings that
    delegate to the asset list, so they move the selection whichever pane has focus.
    The overview table's cursor follows the selection (one-way; the table itself is
    not focusable).
  * After the filter (`Enter` / `Esc`), focus returns to the pane that had it before `/`.
* No dedicated maximize key and no `[ui] default_focus` option (keep it simple).

## D-020 Partial collector runs *(owner; details: agent defaults accepted)* — 0.3.0

* **Context:** Refresh one provider or one asset without spending requests on the
  whole watch-list. `-p NAME` existed already.
* **Decision:** `asset_vwr-collect -a SYMBOL` (repeatable). Matches the config
  `symbol`, case-insensitive (not `provider_symbol`). With `-p`, both must match
  (AND). A symbol configured for two providers is fetched from both. Works with
  `--full` (one asset's history after a split). No interval filter.
* Unknown `-p` / `-a` names, or a `-p` + `-a` combination that matches nothing, exit
  with code 2 and list the valid names (before: an unknown `-p` silently did nothing).
* Disabled providers stay skipped; when explicitly selected, a warning is logged.
* **Partial marker:** `Cache.provider_status()` also returns the number of distinct
  symbols of the provider's last run. The info pop-up shows *partial: n/m assets*
  when `0 < n < m`. No schema change (no `SCHEMA_VERSION` bump).

## D-021 Version 0.3.0 *(owner)*

* Features D-016 … D-020. The version is a literal in `pyproject.toml` and
  `asset_vwr/__init__.py`; `tests/test_config.py::test_version_consistent` keeps them in
  sync. Not read via `importlib.metadata`, because the `.pyz` build deletes the
  `*.dist-info` directories.
* `sbom.cdx.json`: the asset_vwr component was updated to 0.3.0 by hand
  (dependencies unchanged). Regenerate it with `cyclonedx-py environment` when
  dependencies change.

## D-022 FX pairs via Yahoo *(owner; details: agent defaults accepted)* — 0.3.1

* **Context:** The owner wants the main FX pairs: EUR/USD, EUR/CHF, EUR/GBP. Other
  provider options were reviewed on 2026-12-06 (Twelve Data, Alpha Vantage, EODHD,
  Finnhub, FMP, Tiingo, Stooq, CoinGecko, Kraken, ECB). None offers Vienna/Xetra data
  for free; the free plans of Tiingo forbid persistent storage, Finnhub has no free
  candles, Stooq now needs a captcha-issued key. No new provider was added.
* **Options:** (a) Yahoo tickers `EURUSD=X` etc. with the existing provider,
  (b) ECB Data Portal (official, keyless, but only one daily reference rate, no
  intraday), (c) a keyed FX API.
* **Decision:** (a). Checked live on 2026-12-06: daily history from 1999–2003 and 5m
  bars for EURUSD=X, EURCHF=X, EURGBP=X, USDCHF=X, GBPUSD=X. Daily bars are indexed
  at 00:00 Europe/London; the provider already takes the date in the exchange time zone
  (D-009), so no special handling. Volume is always 0.
* **Details:**
  * Config symbol without `=X` (`EURUSD`), Yahoo ticker in `provider_symbol`;
    `currency` = quote currency. `-a EURUSD` refreshes one pair (D-020, unchanged; the
    Yahoo ticker is not accepted as an alias — one name per asset).
  * Price display: 4 decimals for `fx` (`analytics.FX_DECIMALS`). New optional per-asset
    `decimals` (int 0..10) overrides for any type, e.g. JPY pairs. Applies to the detail
    title, overview table and scopes table; the chart axis stays automatic.
  * Volume for `fx` is shown as `-` (display only; the 0 values stay in the cache).
  * Weekend daily bars: Yahoo returned a flat Sunday daily bar for EURCHF=X (from a
    stale weekend quote), which made 1D compare Sunday with Friday. The Yahoo provider
    drops daily bars dated Sat/Sun for `fx` assets (`frame_to_bars(skip_weekend=...)`).
    Intraday bars are kept (Sunday 22:00 UTC onwards is real trading). The quote may
    still carry a weekend timestamp, so `Upd` can show a weekend age for a pair.
  * Intraday scopes treat fx like stocks (sessions = UTC days). FX trades about
    Sun 22:00 – Fri 22:00 UTC, so on Sunday night 1D shows only the first hours.
  * Example config: the three EUR pairs at the end of the list (config order = unsorted
    order). `--init` never overwrites; README has a paste-ready block.
* **Consequences:** No schema change, no new dependency, +2 requests per pair and run.
  ECB (b) stays an option for an official daily reference rate.

## D-023 Version 0.3.1 *(owner)*

* Feature D-022. Version bumped in `pyproject.toml`, `asset_vwr/__init__.py` and the
  asset_vwr component of `sbom.cdx.json` (dependencies unchanged).

## D-024 News key `n` *(owner; details: agent defaults accepted)* — 0.3.2

* **Context:** Quick access to current news for the selected asset, without building
  a news feed into the app (D-003: the viewer does not fetch).
* **Decision:** `n` opens a web search in the default browser via Python's stdlib
  `webbrowser` (no new dependency; works in the `.pyz`). Not `App.open_url()`: it
  returns nothing, so a failure could not be detected.
  * `[ui] news_url` (default Google `https://www.google.com/search?q={query}`, owner
    choice; must contain `{query}`, must be http/https) and `[ui] news_query` (default
    `{name} {symbol} news current price`; placeholders `{name} {symbol}
    {provider_symbol} {type}`; unknown placeholders are a config error).
  * `{name}` = config name, else provider name; dropped if empty or equal to the
    symbol. Whitespace collapsed; the query is URL-encoded with `quote_plus`, inserted
    with `str.replace` (other braces in the URL survive).
* **Browser detection** (`news.has_desktop`): Windows and macOS always; Linux/Unix
  only with `$DISPLAY`, `$WAYLAND_DISPLAY` or `$BROWSER`. Reason: without a graphical
  session `webbrowser` falls back to console browsers (lynx, w3m) that would draw over
  the TUI. When `$BROWSER` is set and there is no display, or on WSL
  (`$WSL_DISTRO_NAME`), `news.run_browser_env` runs it inside `App.suspend()`: a
  console browser gets the terminal and the TUI returns after. Own launcher instead of
  `webbrowser`, because `webbrowser` treats a non-zero exit as failure and
  `explorer.exe` commonly exits with 1 even when the URL opened; it also cannot pass
  arguments in `$BROWSER`. Success = the command started (exit code ignored).
* **No browser** (no desktop, or `webbrowser.open` returns False / raises): modal
  `NoBrowserScreen` titled *No browser configured* with the URL as selectable text;
  the URL is also sent to the clipboard with OSC 52 (`App.copy_to_clipboard`), which
  some terminals ignore — hence the wording "if your terminal supports it".
  `Esc` / `Enter` / `q` / `n` close it.
* **WSL** (owner: document it): counts as Linux. Without WSLg → pop-up. Recommended:
  `BROWSER=explorer.exe` (part of Windows; opens the Windows default browser). With
  WSLg, `xdg-open` needs a Linux browser inside WSL. `wslview` (wslu) was checked on
  2026-12-06: GPL-3.0 and archived since 2025-03-01 → mentioned, not recommended.
* **Not done:** a second key for the Yahoo Finance news page (owner: skip).
* **Note (0.3.3, D-028):** the `BROWSER=explorer.exe` recommendation is superseded;
  WSL now uses `rundll32.exe` without any setup.

## D-025 Copyright holder *(owner)* — 0.3.2

* LICENSE: `Copyright (c) 2026, Javor Evstatiev <javor.evstatiev@3pplus.at>` (was
  "asset_vwr contributors"); BSD-3-Clause text unchanged. `pyproject.toml` authors
  updated. The info pop-up shows `© 2026 Javor Evstatiev <javor.evstatiev@3pplus.at> ·
  BSD-3-Clause` from constants in `asset_vwr/__init__.py`;
  `tests/test_config.py::test_copyright_matches_license` keeps them equal to LICENSE.

## D-026 Version 0.3.2 *(owner)*

* Features D-024, D-025. Version bumped in `pyproject.toml`, `asset_vwr/__init__.py`
  and the asset_vwr component of `sbom.cdx.json` (dependencies unchanged).

## D-027 Windows: collector without a lock *(owner)* — 0.3.3

* **Context:** On Windows `asset_vwr-collect` failed at import time:
  `ModuleNotFoundError: ... 'fcntl'`. `fcntl.flock` on `cache.lock` was the only
  Unix-only code (D-002).
* **Options:** (a) `msvcrt.locking` on Windows (stdlib, about 15 lines), (b) no lock
  on Windows, accept the risk, (c) an exclusive lock file created with `O_EXCL`
  (stale after a crash, blocks later runs).
* **Decision:** (b), owner choice. `fcntl` is imported in a `try`; without it
  `collector.run_lock()` takes no lock and logs *"file locking not available on this
  platform ... overlapping collector runs are not prevented"*. Owner asked for a debug
  note; the collector has no debug level (`-v` = INFO), so it is logged at INFO, i.e.
  visible with `-v` only. Unix behaviour unchanged.
* **Accepted risk:** two overlapping runs on Windows both write. Data stays
  consistent: writes are `INSERT OR REPLACE` (idempotent, D-006) and SQLite waits up to
  30 s for a busy database. Worst case: duplicate requests to the provider (rate
  limits), or a fetch fails with *database is locked* and is logged in `fetch_log`
  (exit code 1); the next run fills the gap. README: don't schedule overlapping runs
  (Task Scheduler: "Do not start a new instance").
* **Also (Windows):** `Cache.open_ro` built its URI as `f"file:{path}?mode=ro"`. That
  silently opened the wrong file for paths containing `?`, `#` or `%` (checked: the
  viewer would have seen an empty database) and is fragile for `C:\...` paths. Now
  `Path.absolute().as_uri() + "?mode=ro"` (`file:///C:/...`, percent-encoded); same
  result on Linux. Test: `tests/test_cache.py::test_open_ro_odd_path_characters`.
* **Not changed:** default paths stay XDG-style (`%USERPROFILE%\.config\asset_vwr`,
  `%USERPROFILE%\.cache\asset_vwr`); `$ASSET_VWR_CONFIG`, `-c`, `$XDG_*` and
  `[general] cache_path` work on Windows too. Not tested on a real Windows machine by
  the agent; the owner tests there.

## D-028 WSL: open the browser with rundll32.exe *(owner)* — 0.3.3

* **Context:** In WSL, `BROWSER=explorer.exe` (recommended in D-024) opened File
  Explorer instead of the browser. Owner test on 2026-12-08:
  `explorer.exe "https://www.google.com/search?q=Apple+AAPL+news+current+price"` opens
  File Explorer, `explorer.exe "https://google.com"` the browser, and
  `rundll32.exe url.dll,FileProtocolHandler "<same URL>"` the browser. So it is not a
  quoting problem (the URL is passed as one argument without a shell); `explorer.exe`
  does not accept URLs with a query string.
* **Decision:**
  * WSL (`$WSL_DISTRO_NAME` set) counts as a desktop (`news.has_desktop`).
  * WSL **without** `$BROWSER`: `news.open_default` runs
    `rundll32.exe url.dll,FileProtocolHandler <url>` (`news.WSL_OPENER`), output
    discarded, exit code ignored, no TUI suspend (it returns at once). If it cannot be
    started (interop disabled): Python's `webbrowser` only with WSLg (`$DISPLAY` /
    `$WAYLAND_DISPLAY`), else the *No browser configured* pop-up — without a display
    `webbrowser` could start a console browser over the TUI.
  * WSL **with** `$BROWSER`: unchanged, `$BROWSER` wins (run via `run_browser_env`
    inside `App.suspend()`). `explorer.exe` is not rewritten silently (owner: no hidden
    magic); the README explains why to remove it.
  * The command actually run is logged at DEBUG (`asset_vwr.news` logger).
* **Consequences:** WSL works without setup. Users who followed the 0.3.2 README must
  remove `export BROWSER=explorer.exe` (or set
  `BROWSER="rundll32.exe url.dll,FileProtocolHandler"`). `wslview`: see D-024 (not
  recommended).

## D-029 Footer order: Info last *(owner)* — 0.3.3

* Footer key hints follow `AssetVwrApp.BINDINGS` order. `i Info` moved from after
  `Sort` to the end, after `/ Filter` — least important. Footer now: Quit, Table/Chart,
  +Scope, -Scope, Sort, News, Refresh, Real-time, Filter, Info (`^p palette` stays on
  the right). The README key table already listed `i` after `/`.
  `tests/test_ui.py::test_footer_order_info_last` pins the order.

## D-030 CSV file provider *(owner: 6A; details: agent defaults accepted)* — 0.3.3

* **Context:** Some assets are not available from any provider (a fund, a private
  holding, a property valuation). Owner idea: a generic data loader (CSV, maybe Excel).
* **Options:** (A) a built-in provider that reads local CSV files during the normal
  collector run, (B) a one-off import command that writes older history into an
  existing asset of another provider (e.g. Yahoo), (C) Excel (`.xlsx`) input.
* **Decision:** (A) now. Type `csv`, module `providers/csv_file.py`, class
  `CsvProvider`; example instance name `csv` (owner choice over `manual`, `local`,
  `files`), so `asset_vwr-collect -p csv`.
  * Stdlib only (`csv`); no new dependency, no schema change, viewer unchanged (D-003).
  * Options: `dir` (required; `~` and `$VARS` expanded), `files` (optional
    `{ SYMBOL = "name.csv" }`, relative to `dir` or absolute; default
    `<provider_symbol or symbol>.csv`), `delimiter` (`auto` | `,` | `;` | tab;
    auto = `;` if the header has more `;` than `,`), `decimal` (`auto` | `.` | `,`;
    auto = `,` for `;` files, else `.`, the Excel convention, so one provider can read
    both styles — the shipped examples use one each), `currency` (default for its
    assets; per-asset `currency` wins).
  * Format: header row required; column names case-insensitive, any order; `date`
    (`YYYY-MM-DD`) and `close` required, `open`/`high`/`low`/`volume` optional, other
    columns ignored. Blank lines and `#` lines skipped; UTF-8 with or without BOM
    (Excel). Same date twice: last row wins. Numbers are strict: no thousands
    separators, and the "other" separator is an error (`1,5` with decimal `.`), so a
    wrong setting fails instead of loading values off by 10x.
  * A bad row fails the whole file with `file:line` in the error (recorded in
    `fetch_log`, D-015) — no half-loaded files. Other assets continue.
  * Daily only: `intervals` defaults to `["1d"]` for type `csv` (config.py); other
    intervals are a per-fetch error. Incremental runs return rows from the collector's
    start date (last bar − 5 days), `--full` / first run the whole file.
  * `fetch_quote` returns only `currency`/`name` (no price), so the price is the last
    bar's close (existing `compute_stats` logic).
  * Example data (made up, marked in a `#` line): `src/asset_vwr/examples/DEMOFUND.csv`
    (daily, all columns, `,` / `.`), `DEMOHOUSE.csv` (monthly, close only, `;` / `,`).
    Shipped as package data; `config.example.toml` has a commented `[providers.csv]`
    block. `--init` unchanged.
* **Limits (documented in PROVIDERS.md and README):** no intraday (1D/5D use daily
  bars; with sparse data, e.g. monthly, the 1D/5D chart has fewer than two points and
  shows "no cached data", and "1D" Chg % is the change since the previous row); no
  real-time or automatic updates; rows removed from a file stay in the cache (D-006);
  no older history for an asset of another provider (B); no `.xlsx`; no currency
  conversion, split or dividend handling; asset `type` must still be one of
  stock/etf/crypto/fx.
* **Not done:** (B) deferred — it would mix two sources under one provider key, and
  adjusted (Yahoo `auto_adjust`) vs unadjusted prices would show a jump at the seam.
  (C) Excel needs `openpyxl` (new dependency); Excel can save CSV.

## D-031 Version 0.3.3 *(owner)*

* Changes D-027 … D-030. Version bumped in `pyproject.toml`, `asset_vwr/__init__.py`
  and the asset_vwr component of `sbom.cdx.json` by hand (dependencies unchanged).
  `pyproject.toml`: classifier `Operating System :: Microsoft :: Windows` added, package
  data `examples/*.csv`.

## D-032 Holdings in the config *(owner)* — 0.4.0

* Optional `holdings` per `[[assets]]` entry: integer or float ≥ 0 (booleans and strings
  rejected, like `decimals`). Not set = watch only; the value shows `-` (owner: "no
  holdings should be '-', not '1'"). `0` is allowed (position closed, still watched).
* Holdings live only in the config. **No schema change** — the cache already stores the
  trading currency in `quotes.currency`; `SCHEMA_VERSION` stays 1, no cache rebuild.
* Start of the "portfolio" chapter, deliberately minimal (owner: "keep it simple").
  **Out of scope:** cost basis, profit / loss, transactions, holdings history, value
  chart, % change of the total or of a value. These need their own SQLite tables and a
  new decision.

## D-033 Value in the base currency; prices never converted *(owner)* — 0.4.0

* Value = holdings × current price (the same price as the detail title: freshest of
  quote / intraday / daily). It is shown in the base currency only:
  `10 × 183.45 USD = 1,702.10 EUR`. Prices stay in their trading currency.
* `[general] base_currency`, default `"EUR"`, any 3-letter code (stored upper-case).
* FX holdings use the same formula: units of the base currency of the pair
  (`EURCHF`, `holdings = 1000` = 1000 EUR → value in CHF → converted). The pair is
  read from `symbol` or `provider_symbol` (`EURCHF`, `EUR/CHF`, `EURCHF=X`); an fx asset
  with holdings and no recognisable pair is a config error.

## D-034 Conversion with the cached fx pairs *(owner: "use the FX pairs we already have")* — 0.4.0

* Rates come from the configured `fx` assets and their cached prices (viewer only, no
  fetch, D-003). For currency C and base B: pair BC → divide, pair CB → multiply. The
  first configured asset wins if a pair is listed twice.
* **No cross rates** (e.g. JPY via USD): keeps the result explainable. Missing pair →
  value `?` with the reason (`no EURJPY pair`), left out of the total, counted as
  `(n excl.)`. Missing currency (CSV without `currency`) → same, reason `no currency`.
* Minor units: `GBp`/`GBX` → GBP × 0.01, `ZAc` → ZAR × 0.01, `ILA` → ILS × 0.01
  (Yahoo reports London listings in pence).
* Known simplification: the latest fx rate is used even if the asset price is from
  another day.

## D-035 Sort by value and the total *(owner)* — 0.4.0

* `value` added to the sort cycle and to `default_sort`: config → A–Z → best → worst →
  value. Largest base value first, then assets with holdings that cannot be converted,
  then assets without holdings; ties keep config order. Independent of the scope.
* The top bar shows `total 123,456 EUR` (whole units), plus `(n excl.)`; hidden when no
  asset has holdings. No % change of the total (owner: "needs more thoughts").

## D-036 Left pane sized once at startup *(owner)* — 0.4.0

* Rows: `SYMBOL  Chg %  value` (value in the base currency, whole units, no currency
  code; the total shows it). The symbol is no longer cut at 11 characters.
* The width is computed **once** after the first cache read: longest symbol + Chg %
  (8) + widest value + 2 cells of headroom (one digit and a separator) + border,
  padding and scrollbar (6). Min 24, max 40 % of the terminal; the symbol column gives
  way first. Owner: no resizing during the session — `r`, real-time, scope, sort and `p`
  never change it. A value that outgrows its column is shown short (`1.2M`).
* `[ui] list_width` (24..200) sets a fixed width instead. Without holdings the pane is
  symbol + Chg % only (narrower than the fixed 40 of 0.3.x).

## D-037 Privacy key `p` *(owner)* — 0.4.0

* `p` masks holdings, values and the total as `•••`; prices and % stay visible; the top
  bar shows `private`. Sorting by value still works while masked (the order is visible,
  the amounts are not). `[ui] start_private = true` starts masked.
* Footer order (D-029): `Private` sits after `Real-time`, before `Filter`; Info stays last.

## D-038 Version 0.4.0 *(owner)*

* D-032 … D-037. Version bumped in `pyproject.toml`, `asset_vwr/__init__.py` and the
  asset_vwr component of `sbom.cdx.json` by hand (dependencies unchanged). New module
  `portfolio.py`, tests in `tests/test_portfolio.py` and `tests/test_ui.py`.

## D-039 Share of the portfolio in the list *(owner)* — 0.4.1

* Last list column: value / total × 100 with one decimal (`15.3%`); `<0.1%` below
  0.05 %; `?` when the value is not convertible; `-` without holdings. Relative to the
  total in the top bar (converted values only), so the shares add up to 100 %.
* No separate sort mode: share = value / the same total, so the order is identical.
  The `value` sort is labelled `value/share`.
* Privacy (`p`) masks the share too (owner: yes — it reveals the mix).
* The list width (D-036) includes the share column (6 cells + 1).

## D-040 Column header in the list *(owner)* — 0.4.1

* Fixed (non-scrolling) header row above the list, aligned with the rows:
  `Symbol  1D %  Value  Share`. The % header follows the scope (`5D %`, `1M %`).
  Without holdings only `Symbol` and the % header.

## D-041 Table view: selected asset only *(owner)* — 0.4.1

* The all-assets overview table is **removed** (owner: it repeats the list; volumes
  across assets are "not so interesting"). Supersedes the overview part of the table
  view described in earlier decisions (D-011 table, D-017 table order, D-022 table
  decimals still apply to the scope table).
* The detail title became an info block, shown above table and chart:
  name · type · exchange (cached quote) · currency · provider (provider symbol); price,
  Chg % (scope), data age; position line `holdings × price = native ≈ base · n% of
  portfolio` (same currency: no `≈` part); `FX <pair> <rate>` when a conversion was used.
* The scope table takes the freed space and keeps Volume (owner).

## D-042 Value and Value chg per scope *(owner)* — 0.4.1

* Two scope-table columns: **Value** = current holdings × the scope's reference price
  (`Ref`), in the base currency at today's fx rate (owner: "todays value of base
  currency"); **Value chg** = today's value − Value, signed and coloured.
* A snapshot with today's holdings, not a position history (there are no transactions).
  Past fx moves are not included. `?` when not convertible, `-` without holdings,
  `•••` when private.
* Supersedes the "no change of a value" part of D-032 / D-035 for the scope table only.
  The total still has no % change.

## D-043 Version 0.4.1 *(owner: version chosen by the agent)*

* D-039 … D-042 on top of 0.4.0. Version bumped in `pyproject.toml`,
  `asset_vwr/__init__.py` and the asset_vwr component of `sbom.cdx.json`.

## D-044 Edit screen for the assets *(owner)* — 0.5.0

* **Context:** assets were maintained by hand in `config.toml`. Owner: make it more
  comfortable — an edit screen to add, delete and modify assets.
* **Options:** (A) keep `config.toml` and let the app write it; (B) a separate
  `assets.toml` owned by the app; (C) an SQLite table (in the cache or a new file).
* **Decision: A** (owner). One source of truth; hand editing, diffs and git keep
  working; the collector needs no change (it reads the config on every run). C was
  rejected: the watch list is configuration, and the cache must stay deletable data.
* Key `e` opens a full-size modal screen (`ui/edit.py`): asset list on the left (config
  order), form on the right with every asset field — symbol, name, type, provider,
  provider symbol, currency, holdings, decimals. `a` add (after the highlighted asset),
  `d` delete (y/n), `Enter` edit in the form, `Shift+↑/↓` move, `Ctrl+S` save, `Esc`
  form → list → close (asks when there are unsaved changes). The viewer's keys are
  inactive while it is open. List markers: `+` new, `*` changed.
* **Edit screen only** (owner): no `--add` / `--remove` command-line options; manual
  edits are done directly in the file. **Assets only** (owner): providers, `[general]`
  and `[ui]` stay hand-edited.
* After a save the viewer reloads the whole config (also hand edits made meanwhile).

## D-045 Writing config.toml: tomlkit, .bak, refuse on change *(owner: A; details: agent)* — 0.5.0

* New viewer dependency **`tomlkit`** (MIT, pure Python, so the `.pyz` still works,
  D-007): the standard library only reads TOML; `tomlkit` writes it and keeps comments,
  blank lines and key order. Checked: 0.15.3 on Python 3.9 and 3.13.
* Only changed fields are written; an emptied optional field removes its key; a new
  asset is written as `symbol, name, type, provider, provider_symbol, currency,
  holdings, decimals` (empty ones left out). An unchanged save is byte-identical
  (tested, also with Windows line endings).
* **Comments between asset tables** (e.g. `# FX pairs ...`) stay at their *position in
  the list*, they do not move with a reordered or deleted asset; the block after the
  last asset (e.g. the commented csv example) stays at the end of the file. Reason:
  tomlkit attaches such lines to the asset *above* them, so moving that asset would
  carry the comment into the middle of the list. Comments *inside* a table (e.g. after
  `holdings = 10`) stay with their asset.
* Assets written as an inline array (`assets = [{...}]`) are not supported by the
  edit screen (error message); the config itself still accepts them.
* **Save:** the file is read again; if it differs from what the screen opened, the save
  is refused ("changed on disk") — the config is local (owner: not shared, but may be
  copied), so no merging. Else the old file is kept as `config.toml.bak` (one
  generation), the new text goes to `config.toml.tmp` and replaces the file with
  `os.replace` (atomic on Linux and Windows); file mode kept; a symlinked config is
  written through the link.

## D-046 Fetch from the viewer: `f` / `F` start the collector *(owner)* — 0.5.0

* **Context:** a new asset has no data until the next cron run. Fetching *inside* the
  viewer would pull yfinance / pandas / numpy into it (breaks the pure-Python `.pyz`,
  D-007) and revisit D-003.
* **Decision:** the viewer starts **`asset_vwr-collect` as a separate process** — the
  same program cron runs — as D-003 foresaw. `f` fetches the selected asset
  (`-a SYMBOL`), `F` everything after a y/n question (Yahoo rate limits). Both keys
  (owner: "both, great idea"). Always with `-v`; the output is shown live in a pop-up
  (owner: "output is good") with the result from the exit code (0 ok, 1 a fetch
  failed, 2 config error; "skipped" when cron holds the lock).
* One run at a time; `f` / `F` during a run reopen its output. Closing the pop-up
  leaves the run going (top bar: `fetching …`); when it ends the viewer re-reads the
  cache. Quitting the viewer stops a running fetch (the cache stays consistent:
  upserts in transactions).
* Finding the collector: `[general] collector_cmd` (list or string), else
  `asset_vwr-collect` next to the running Python (venv `bin/` or `Scripts\`), else on
  `PATH`. None found → "collector not available" (e.g. a viewer-only `.pyz` machine).
  The config path in use is passed with `-c`.
* Overlap with cron: the collector's lock (Unix) skips the second run; on Windows
  there is no lock and the worst case is a duplicate fetch (D-027).
* After saving new or renamed assets the edit screen asks **"Fetch now? (y/n)"** (owner:
  prompt), which also shows whether a new symbol works.

## D-047 Checks in the edit screen *(owner + agent)* — 0.5.0

* Before writing: symbol required, no spaces, unique per provider; type from the list;
  provider configured; currency 3 letters (case kept: `GBp` is valid); **an fx asset
  needs a currency**; holdings a number ≥ 0 (`0,25` and `1_000` accepted; written as
  int when whole); decimals an integer 0..10. Then the new text goes through the same
  `parse_config` as viewer and collector (e.g. fx holdings need a recognisable pair).
  Errors are listed in the screen; nothing is written.
* No online symbol check (that would be a fetch, D-003) — the "Fetch now?" prompt
  (D-046) covers it.
* `csv` assets: a missing CSV file is a **warning** after the save, not an error (the
  file may be created later). The path rule moved to `paths.csv_file_path`, shared by the
  provider and the edit screen (which must not import `asset_vwr.providers`).

## D-048 Delete keeps data; rename does not move history *(owner)* — 0.5.0

* Deleting an asset removes only its `[[assets]]` table; its rows stay in the cache
  (D-006). Adding it again later shows the old history.
* Renaming a symbol asks first: the cached history stays under the old symbol, the new
  symbol starts empty; **nothing is moved** (owner: "no history move"). Renamed assets
  are offered for "Fetch now?" like new ones.

## D-049 Edit screen ignores privacy mode *(owner)* — 0.5.0

* Holdings are shown as plain numbers in the edit screen even when `p` (D-037) is on
  (owner: "don't worry about edit mode").

## D-050 Left pane sized again after a save *(agent)* — 0.5.0

* Exception to D-036: after the edit screen saved, the left pane width is computed once
  more (new symbols, or the first holdings, would not fit otherwise). Still no resizing
  on `r`, real-time, scope, sort or `p`.

## D-051 Version 0.5.0 *(owner)*

* D-044 … D-050 on top of 0.4.1. Version bumped in `pyproject.toml`,
  `asset_vwr/__init__.py` and `sbom.cdx.json` (asset_vwr components; `tomlkit` added by
  hand). New modules `config_edit.py`, `fetch.py`, `ui/edit.py`, `ui/dialogs.py`; tests
  in `tests/test_config_edit.py`, `tests/test_fetch.py`, `tests/test_edit_ui.py`.
  Footer: Quit, Table/Chart, +Scope, -Scope, Sort, News, Refresh, Fetch, Fetch all,
  Real-time, Private, Filter, Edit, Info (Info stays last, D-029).

## D-052 Compact footer without palette hint *(agent)* — 0.5.0 — superseded by D-053

* With 14 hints the default footer cut off Edit and Info even at 140 columns.
  `Footer(compact=True, show_command_palette=False)`: all hints fit at about 140
  columns; on narrower terminals the right-most (least important) hints are cut, as
  D-029 intends. The command palette still opens with `ctrl+p`, it is just not shown.

## D-053 Shorter footer, combined hints, palette hint back *(owner)* — 0.5.1

* Owner: the `^p palette` hint should stay in the lower right corner. To make room
  (option A of three: shorten labels / drop hints / accept cut-off / move to top bar):
  `View` (was Table/Chart), `+,- Scope` (was +Scope, -Scope), `f,F Fetch (all)` (was
  Fetch, Fetch all), `RealTime` (was Real-time). Labels chosen by the owner. Order:
  Quit, View, Scope, Sort, News, Refresh, Fetch (all), RealTime, Private, Filter, Edit,
  Info, then `^p palette`. About 135 columns; narrower cuts from the right (D-029).
  `Footer(compact=True)`, palette hint shown.
* **Mouse** (owner: "mouse navigation is a nice feature"). A Textual footer click sends
  the hint's key, so one hint can run only one action. Option 1 chosen (over separate
  hints, which do not fit, and click-position hit tests, which need Textual internals):
  * The two combined hints are separate bindings on click-only keys `f19` / `f20`
    (`CLICK_SCOPE`, `CLICK_FETCH` in `ui/app.py`) with `key_display` `+,-` / `f,F`;
    the real keys `+` `-` `f` `F` are bound with `show=False` and behave as before.
  * Click on `+,- Scope` → `scope_cycle`: next scope, MAX wraps to 1D. The keys still
    stop at the ends (no wrap), so the keyboard never jumps from MAX to 1D.
  * Click on `f,F Fetch (all)` → `FetchMenuScreen` (`ui/dialogs.py`): buttons Selected
    / All / Cancel (keys f / F / Esc too). `All` starts at once — choosing it is the
    confirmation; the `F` key keeps its y/n (D-046).
  * Not clickable (owner: leave as it is): the scope in the list header.
* Value column and scope (owner question, no change): the list's Value is today's value
  (holdings × current price, D-033) and does not depend on the scope; sort by value is
  scope-independent (D-035). Per-scope values are in the scope table (D-042).
* Version 0.5.1 (owner), on top of the pushed 0.5.0.

## D-054 List label: symbol or name *(owner)* — 0.5.2

* Owner: with ISINs as symbols the list is hard to read. The first column of the list
  shows either the symbol (default) or the name.
* Name = config `name`, else the cached provider name (`Stats.name`), else the symbol.
  Capped at `[ui] name_width` (owner: config setting, default 16; integer 8..40); a
  longer name is cut to `name_width - 1` characters + `…` (`portfolio.fit_label`).
  Provider whitespace (newlines, runs of blanks) is collapsed.
* Switching — owner: all three ways:
  * `[ui] list_label = "symbol" | "name"` — the mode at startup.
  * Key `l`, **no footer hint** (the footer is full, D-053); listed in the Info pop-up
    ("More keys"), the README and the command palette.
  * Click on the column header (`ListHeader` in `ui/app.py`).
  Switching is session state; it never writes the config. An edit-screen save keeps it.
* Header reads `Name` in name mode. Sort A–Z sorts by the shown label
  (`sort_indices(labels=...)`), so by name in name mode.
* The left pane is sized again on each switch (exception to D-036, like D-050); a fixed
  `[ui] list_width` still wins and names are cut with `…` to fit it. Symbols keep the
  old hard cut. Names that arrive later (first collector run while the viewer is open)
  do not resize the pane until the next switch, save or start.
* Unchanged: filter (matches symbol and both names), detail title (symbol + name), edit
  screen (symbol, the key in `config.toml`).
* Footer and top bar stay where they are (owner: "no, leave footer as is"). Keys at the
  bottom, status at the top is the usual terminal layout (htop, mc, nano, Textual).
* Version 0.5.2 (owner), on top of the pushed 0.5.1.

## D-055 Theme saved in the config *(owner)* — 0.5.3

* Owner: a theme picked in the palette is saved as a UI setting; the config has a
  default theme.
* `[ui] theme` (default `"textual-dark"`, Textual's default) is applied at startup.
  `config.py` only checks it is a non-empty string (the collector loads the config and
  must not import Textual); the viewer checks the name against `available_themes`, warns
  and keeps the default for an unknown one.
* Every theme change after startup (palette "Change theme", any later source) is written
  at once through `config_edit.save_ui_theme`: tomlkit, other content and comments kept,
  an existing `theme` line keeps its comment, a missing `[ui]` table is added; written
  with `save` (atomic, `.bak`). Exception to D-054's "session state never writes the
  config", by owner request. No config file (built-in defaults): not saved.
* A theme save replaces `config.toml.bak` like an edit-screen save does.

## D-056 Total change over the scope in the top bar *(owner)* — 0.5.3

* Owner: see at a glance "your assets gained 10,000 EUR in the selected period", next to
  the total. Options discussed: top bar next to the total (chosen), footer, a per-row
  change column, a breakdown pop-up.
* Shown after the total: `+10,000 EUR (+7.0%) 5D`, green / red / white like Value chg,
  `•••` in privacy mode, `(n excl.)` when held assets have no value or no reference
  price for the scope. Follows the scope (`+`/`-`).
* Calculation = sum of the table's "Value chg" (D-042): current holdings × scope
  reference price, today's fx rate. A price effect on today's holdings, not P&L
  (P&L stays in the backlog). The % is relative to the summed start value.

## D-057 Wider default left pane *(owner)* — 0.5.3

* Owner: the left pane (18 columns of content with few short symbols) should be wider
  by default: 22 columns. The sized pane is at least `LIST_AUTO_MIN_WIDTH = 28` cells
  (22 + 6 chrome). A fixed `[ui] list_width` still allows 24..200 and wins.

## D-058 Edit screen opens on the viewer's asset *(owner)* — 0.5.3

* Owner: "if I had AAPL open, select AAPL in edit mode". `EditScreen(select=symbol)`;
  falls back to the first list row.

## D-059 Edit screen lists assets A–Z *(owner, agent detail)* — 0.5.3

* Owner: sort the edit list alphabetically, assets are hard to find. Sorted by symbol
  (the edit list's first column), case-insensitive; new rows without a symbol last.
  The list is re-sorted on add / delete / order switch, not while typing.
* Agent: the file keeps config order (it is the viewer's `config` sort, and Shift+↑/↓
  edits it). So the list is a view (`EditScreen.order`), and key `o` switches between
  A–Z (default) and config order; Shift+↑/↓ only moves in config order (in A–Z it shows
  a hint). Without `o` reordering would have been lost.
* Arrow keys in the viewer's table view (planned 2026-12-14) are not part of 0.5.3.

## D-060 Exclude assets from the total for the session *(owner, agent detail)* — 0.5.4

* Owner: "my portfolio may be 5 % under water, but only because Bitcoin performed badly" —
  see the portfolio without one or more assets, temporarily.
* Key `x` excludes / includes the selected asset; `X` includes all again (like `f` / `F`).
  Session only (owner): kept in `AssetVwrApp.excluded` by symbol, never written to the
  config; survives refresh, real-time reloads and fetch; an edit-screen save drops
  symbols that no longer exist (deleted or renamed asset).
* Excluded assets leave the total, the total change (D-056) and the share base (D-039):
  `portfolio.without` filters the values before `total` / `share` / `total_change`. The
  change % is the change of what remains, not "old total minus the asset". Owner: the
  totals must match — the top-bar total is the sum of the Value cells that still show a
  number (computed from exact values; adding rounded cells by hand can differ by 1).
* Display — options discussed: name prefix marker (`-`, `x`, `✕`; would cost 2 cells of
  the label or resize the pane), dimmed row (owner: can be unreadable), value in
  parentheses, strikethrough (not in older terminals). Owner chose the columns:
  * Value cell shows `excl.` (yellow; also in privacy mode, also for an asset without
    holdings — owner: set the marker anyway). Share cell shows `-`; the asset's own %
    stays. No layout change: `excl.` fits the minimum value column (5).
  * Top bar: only a short `excluded` hint (owner: the title is crowded; no names, no
    count), shown in privacy mode too. All held assets excluded: `total: all assets
    excluded`. The existing `(n excl.)` still means "no value / no reference price".
  * Detail pane: **EXCLUDED FROM TOTAL** (black on yellow) above the asset, `(x to
    include)`; the position line shows the real value without the "% of portfolio".
* Sort by value keeps using the real value (D-035), so `x` never moves rows.
* No asset selected: `x` shows a warning. Without any holdings there is no value column,
  so the marker shows only in the detail pane and the top bar.

## D-061 Footer: `x,X Exclude` replaces `t RealTime` *(owner)* — 0.5.4

* Owner: squeeze the exclude hint in; real-time mode is a niche use case, hide its hint.
  `t` stays bound and is in the command palette, the README and the Info pop-up
  ("More keys", with the interval and on/off).
* `x,X Exclude` is a combined hint on click-only key `f21` (`CLICK_EXCLUDE`, as D-053):
  a click excludes / includes the selected asset. Label not "Exclude (all)", because `X`
  includes all. One column longer than `t RealTime`: about 136 columns with `^p palette`.
* Version 0.5.4 (agent), on top of 0.5.3. The table-view arrow keys (planned 2026-12-14)
  are still not included.

---

## Backlog (not decided)
* CSV history import into an existing asset (D-030 option B):
  `asset_vwr-collect --import FILE -a SYMBOL`.
* An `other` asset type (for CSV assets that are neither stock, ETF, crypto nor FX).
* Web-scraper provider (`providers/scraper.py`) — planned by owner.
* More data providers: Kraken (crypto, keyless, last 720 bars), ECB reference rates,
  EODHD (paid, covers Vienna/Xetra) — see D-022 context.
* Candlestick chart + volume panel; overlays (SMA/EMA).
* Collector daemon mode / systemd timer example.
* ~~UI-triggered fetch~~ — done in 0.5.0 as a separate collector process (D-046).
* Normalised multi-asset comparison chart.
* ~~Portfolio quantities / value~~ — done in 0.4.0 (D-032 … D-037).
* Portfolio, next steps: cost basis, profit / loss, transactions, % change of the total
  (own SQLite tables; owner: "needs more thoughts").
* All-assets overview table behind a key (removed in 0.4.1, D-041).
