# AGENTS.md — guide for LLM agents and contributors

Read this file and `docs/DECISIONS.md` before changing anything. Decisions there
were made with the project owner; do not silently reverse them. If a change
requires revisiting one, add a new decision entry (superseding the old one)
rather than editing history.

## What this is

`asset_vwr`: terminal asset watcher. A cron-run **collector** fetches market data
from pluggable **providers** into a **SQLite cache**; a Textual **viewer** shows
it in two panes. See README.md for user docs.

## Hard constraints

1. **Python 3.9 compatible.** RHEL 9 ships 3.9 (must run there); RHEL 8 (via
   `python39` or newer) and Ubuntu 24.04+ (3.12) should work.
   * Use `from __future__ import annotations`; `Optional[X]`, `List[X]` in
     runtime-evaluated places (dataclass fields are fine with the future import,
     but `typing` generics are used for consistency).
   * No `match`, no `X | Y` at runtime, no `tomllib` without the `tomli` fallback,
     no `zoneinfo`-only features beyond 3.9, no `datetime.UTC` (3.11+).
   * Test with a 3.9 interpreter before committing (`uv python install 3.9` works).
2. **The viewer never fetches from providers** (D-003). `ui/` and `analytics.py`
   must not import `asset_vwr.providers` or any network library. The viewer opens
   the cache read-only and must not create it. `f` / `F` start `asset_vwr-collect`
   as a separate process (D-046) — never call collector or provider code in-process.
3. **Viewer stays pure Python** so it can run from a `.pyz` (D-007). No compiled
   dependencies in `[project] dependencies`. No file-based resources read via
   filesystem paths — use inline CSS and `pkgutil.get_data`.
4. **Collector is one-shot and sequential** (D-002): providers in config order,
   assets in config order, intervals in config order. No threads/async. One
   failing fetch must not stop the run — catch *any* exception from provider
   code, record it in `fetch_log` (D-015).
   Test live collection on Python 3.9 and a current Python: pip installs
   different yfinance versions with different return types (D-008).
5. **Cache accumulates** (D-006). No pruning logic. Schema changes need a
   `SCHEMA_VERSION` bump and a migration in `Cache.open_rw`.
6. **Keep it simple.** The owner asked explicitly not to over-engineer.
   Prefer stdlib. New dependencies need a decision entry.
7. **Venv documentation.** Any new external library must be added to
   `pyproject.toml` *and* the README "Setup" table, with the reason.
8. Licence BSD-3-Clause. Only add dependencies with compatible licences.

## Layout

```
src/asset_vwr/
  __main__.py          python -m asset_vwr / .pyz entry; "collect" subcommand dispatch
  cli.py               `asset_vwr` command (viewer, --init, --print-config)
  collector.py         `asset_vwr-collect` (one-shot, flock, exit codes 0/1/2, -p/-a partial runs)
  config.py            TOML -> Config dataclasses + validation
  config.example.toml  shipped example config (package data)
  config_edit.py       edit screen logic: read / check / render / save [[assets]] with tomlkit
                       (keeps comments, .bak, refuses when changed on disk; D-044 ... D-048)
  fetch.py             find + run the collector as a subprocess for f / F (D-046)
  models.py            Asset, Bar, Quote, ProviderConfig  <- the provider contract
  cache.py             SQLite schema + read/write helpers (WAL)
  analytics.py         pure functions: period stats, chart series, list sort, formatting
  portfolio.py         pure functions: holdings value, fx conversion, total, list width (D-032..D-037)
  paths.py             XDG paths; csv_file_path (shared by csv provider and edit screen)
  providers/
    __init__.py        REGISTRY + lazy loader ("name" or "module:Class")
    base.py            Provider base class, ProviderError
    yahoo.py           yfinance implementation
    csv_file.py        local CSV files, daily bars, stdlib only (D-030)
  examples/            made-up CSV example data (package data): DEMOFUND.csv, DEMOHOUSE.csv
  ui/app.py            Textual app: top bar, AssetList, DetailPane, InfoScreen ('i' pop-up),
                       bindings, rendering, fetch / edit actions
  ui/edit.py           EditScreen ('e', D-044)
  ui/dialogs.py        ConfirmScreen (y/n), FetchScreen (collector output, D-046),
                       FetchMenuScreen (click on "f,F Fetch (all)", D-053)
tests/                 pytest; fakeprov.py is a test provider; no network
docs/DECISIONS.md      decision log (ADR-style)
docs/PROVIDERS.md      how to write a provider
```

## Conventions

* Timestamps: UTC epoch seconds (int) everywhere. Daily bars at 00:00 UTC of the
  trading date (D-009). Convert to local time only when formatting.
* `Bar.symbol` is always the **config symbol** (`Asset.symbol`), never the
  provider symbol.
* Cache primary key `(provider, symbol, interval, ts)`; writes are
  `INSERT OR REPLACE` (idempotent, overlap re-fetch is safe).
* Errors from providers: raise `ProviderError`; the collector logs and continues.
* UI keys are declared in `AssetVwrApp.BINDINGS`; update the README key table
  when changing them. No priority bindings (D-019): `Tab`/`Shift+Tab` are Textual's
  focus keys, and the filter Input must receive typed characters (`s`, `i`, space …).
  Navigation keys exist both on `AssetList` and app-level (delegating), so they work
  whichever pane has focus.
* Version lives in `pyproject.toml` and `asset_vwr/__init__.py`; a test keeps them equal.
* Run `pytest -q` (all tests must pass, no network) on 3.9 and a current Python.

## Typical tasks

* **Add a provider:** follow docs/PROVIDERS.md; add to `REGISTRY`; add tests with
  mocked responses; document options in `config.example.toml` and README.
* **Add a scope-table column:** `analytics.Stats` + `compute_stats`, then
  `ui/app.py::_render_table` (columns added in `on_mount`); extend `tests/test_analytics.py`.
  There is no all-assets table since 0.4.1 (D-041).
* **Add a sort mode:** `analytics.SORT_MODES` / `SORT_LABELS` + `sort_indices`;
  config validation picks it up; extend `tests/test_analytics.py::test_sort_indices`.
* **Add info to the `i` pop-up:** `ui/app.py::_setup_text` (snapshot at open, D-016).
  The copyright line comes from `asset_vwr/__init__.py` (`__author__`, `__email__`,
  `__copyright_year__`); `tests/test_config.py` keeps `__copyright__` equal to LICENSE (D-025).
* **News key `n`** (D-024): pure helpers in `news.py` (query/URL building, desktop
  detection); `ui/app.py::action_news` opens the browser or `NoBrowserScreen`. Tests must
  monkeypatch `news.has_desktop` / `news.open_default` (and `news.subprocess.call` for
  `run_wsl_opener`) — never start a real browser. WSL uses `rundll32.exe`, not
  `explorer.exe` (D-028).
* **Windows** (D-027): the code must import and run without Unix-only modules
  (`fcntl`, `pwd`, `grp`, `termios`, ...). The collector runs without a lock there;
  build SQLite URIs with `Path.as_uri()`, never by string formatting.
* **CSV provider** (D-030): format rules live in `providers/csv_file.py::parse_csv`;
  keep docs/PROVIDERS.md "CSV files" (incl. "can / cannot") in sync with it.
* **Holdings / values** (D-032 … D-037): logic in `portfolio.py` (no cache or provider
  imports); `ui/app.py::_compute_values` builds values after each reload. Prices are never
  converted, only values. Conversion: one configured fx pair, direct or inverse, no cross
  rates. The left pane width is set once in `_size_list` and must not change during the
  session. The list header (`portfolio.list_header`) must stay aligned with the rows.
  Shares are relative to the total of *converted* values. Holdings are config only — do not store them in the cache; cost basis / P&L /
  transactions need their own tables and a new decision.
* **Edit screen `e`** (D-044 … D-050): file logic only in `config_edit.py` (no Textual);
  `ui/edit.py` is the screen. A new asset field needs: `models.Asset`, `config.parse_config`,
  `config_edit.FIELDS` / `LABELS` / `_form_values` / `check_rows` (and `_apply` if it is
  not a string), a form widget in `ui/edit.py`, tests in `tests/test_config_edit.py`.
  An unchanged save must stay byte-identical (`test_render_unchanged_is_identical`).
  Never write config.toml except through `config_edit.save`. Holdings are not masked
  in the edit screen (D-049). After a save `AssetVwrApp.apply_config` reloads and
  sizes the left pane once more (D-050).
* **Fetch keys `f` / `F`** (D-046): `fetch.find_collector` / `collector_args` /
  `FetchRun`; the app keeps one `fetch_run`. Tests use `[general] collector_cmd` with
  `python -c ...` (or `-m asset_vwr.collector` with `PYTHONPATH` = tests + src) — never
  the network.
* **Footer hints** (D-029, D-053): order of `AssetVwrApp.BINDINGS` with `show=True`
  (checked by `test_footer_order_info_last`). Must fit in about 136 columns with the
  `^p palette` hint. Combined hints (`+,- Scope`, `f,F Fetch (all)`, `x,X Exclude`) are bindings on
  click-only keys (`CLICK_SCOPE`, `CLICK_FETCH`, `CLICK_EXCLUDE`) because a footer click sends the hint's
  key; the real keys are bound with `show=False`. Test clicks with `pilot.click` on the
  `FooterKey` (see `tests/test_edit_ui.py`).
* **List label** (D-054): `AssetVwrApp._labels()` is the one place that decides the
  text of the first list column (symbol or capped name); width (`_size_list`), sort A–Z
  and rendering all use it. Hidden key `l` and the `ListHeader` click call
  `action_toggle_label`. Tests: `tests/test_list_label.py`.
* **Theme** (D-055): `[ui] theme` is applied in `AssetVwrApp._start_theme`; the app
  subscribes to `theme_changed_signal` and writes picks with
  `config_edit.save_ui_theme` (tomlkit, `.bak`, atomic). `config.py` must not import
  Textual, so unknown names are checked in the viewer (warning, default theme).
* **Total change** (D-056): `portfolio.total_change` (sum of D-042 "Value chg"), shown
  by `AssetVwrApp._total_change` after the total in the top bar.
* **Edit list order** (D-058, D-059): `EditScreen.rows` stays in config order (that is
  what `render` writes); `EditScreen.order` is the list order (A–Z or config, `o`) and
  `cur` is always an index into `rows`. Map list positions with `order` / `_pos()`.
  The screen opens on `select=` (the viewer's asset).
* **Exclude from the total** (D-060, D-061): `AssetVwrApp.excluded` (set of symbols,
  session only, never saved); `_included()` = `portfolio.without(values, ...)` is what
  `total`, `share` and `total_change` get, so the total equals the sum of the shown value
  cells. Cells: `_list_value` (`excl.`), `_list_share` (`-`); detail pane line in
  `_detail_block`; top bar hint in `_render_status`. `apply_config` drops symbols that are
  gone. Footer: `x,X Exclude` on click-only key `CLICK_EXCLUDE` (`f21`); `t` has no hint.
  Tests: `tests/test_exclude.py`.
* **Add a time scope:** `analytics.SCOPES` (ordered narrow → wide; one scope for
  list, table and chart, D-014); handle it in `compute_stats`/`scope_start`.
* Don't name App attributes after Textual DOM properties (`visible`, `display`,
  `styles`, …) — it silently breaks the widget.
* **FX** (D-022): FX pairs are ordinary Yahoo assets with `type = "fx"`. Price
  decimals come from `analytics.price_digits(asset)` (per-asset `decimals`, else 4 for
  fx, else automatic); volume display is gated by `analytics.has_volume(asset)`. Any new
  price/volume cell in the UI must use both helpers.

## Open items / ideas (not yet agreed)

See the "Backlog" section at the end of docs/DECISIONS.md.
