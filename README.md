# asset_vwr

Terminal financial assets dashboard for people who live in the shell. Stocks, ETFs, crypto and FX pairs in a TUI.

![Graph](docs/financial-assets-viewer1.png)
![Table](docs/financial-assets-viewer2.png)

There are two programs: a viewer and a data collector. 

| Program             | Role                                                                  |
|---------------------|-----------------------------------------------------------------------|
| `asset_vwr-collect` | One-shot collector. Runs all configured providers sequentially and writes to the cache.  |
| `asset_vwr`         | The viewer. Reads the cache. Its edit screen (`e`) maintains the assets in the config. |

The programs share the cache. The collector can be triggered for example by a cron job, or from within the viewer.

Design rationale for every choice is in [docs/DECISIONS.md](docs/DECISIONS.md).

How to add a data provider: [docs/PROVIDERS.md](docs/PROVIDERS.md).

---

## 1. Requirements

* Linux, Python **3.9 or newer** (tested with 3.9 and 3.13). Windows is supported
  since 0.3.3 (see [Windows](#windows)); WSL counts as Linux.
* Internet access for the online collector. Currently there is only Yahoo Finance via `yfinance`.
* A terminal with 256 colours / UTF-8 (braille characters are used for charts).

| OS             | Python                                   | Install prerequisites (as root)                       |
|----------------|------------------------------------------|-------------------------------------------------------|
| RHEL 9         | 3.9 is the default `python3`             | `dnf install python3 python3-pip`                     |
| RHEL 8         | default is 3.6 → install 3.9 or newer    | `yum install python39` (or `python3.11`, `python3.12`)|
| Ubuntu 24.04+  | 3.12 is the default `python3`            | `apt install python3-venv python3-pip`                |

On RHEL 8 use `python3.9` (or `python3.11` / `python3.12`) instead of `python3`
in all commands below.

### Windows

Python 3.9 or newer from python.org or the Microsoft Store. In PowerShell:

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[yahoo]"
asset_vwr --init
asset_vwr-collect -v
asset_vwr
```

* Paths are the same as on Linux, under your user profile:
  `%USERPROFILE%\.config\asset_vwr\config.toml` and
  `%USERPROFILE%\.cache\asset_vwr\cache.sqlite` (`asset_vwr --paths` shows them).
* The collector takes **no lock on Windows** (there is no `fcntl`), so two runs at the
  same time are not prevented. That doesn't damage the cache, but costs extra
  requests and may log a *database is locked* error. Schedule it so runs don't
  overlap; in Task Scheduler set *If the task is already running: Do not start a new
  instance*. `-v` prints a note about it (D-027).
* Use Windows Terminal (or another terminal with UTF-8 and 256 colours).

## 2. Setup (venv)

All external libraries are installed into a project-local virtual environment;
nothing is installed system-wide.

```bash
git clone <repo-url> asset_vwr        # or unpack the tarball / clone the bundle
cd asset_vwr

python3 -m venv .venv                 # RHEL 8: python3.9 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip

# viewer + collector (yfinance provider)
pip install -e ".[yahoo]"
#   viewer only (e.g. on a machine that just reads a shared cache):
#   pip install -e .
#   development (adds pytest):
#   pip install -e ".[dev]"
```

What gets installed:

| Package                       | Used by   | Why                                    |
|-------------------------------|-----------|----------------------------------------|
| `textual`                     | viewer    | TUI framework (panes, keys, tables)    |
| `textual-plotext`, `plotext<6`| viewer    | terminal charts inside Textual         |
| `tomli` (Python < 3.11 only)  | both      | TOML parser (`tomllib` is stdlib on 3.11+) |
| `tomlkit`                     | viewer    | edit screen `e`: writes `config.toml` and keeps your comments (MIT, pure Python) |
| `yfinance` (extra `yahoo`)    | collector | Yahoo Finance provider; pulls in pandas/numpy |

You can always call the tools without activating the venv:
`/path/to/asset_vwr/.venv/bin/asset_vwr` and `.../.venv/bin/asset_vwr-collect`.

## 3. Configure

```bash
asset_vwr --init                      # writes ~/.config/asset_vwr/config.toml (never overwrites)
$EDITOR ~/.config/asset_vwr/config.toml
```

The example config (`src/asset_vwr/config.example.toml`, also printed by
`asset_vwr --print-config`) is commented. In short:

```toml
[providers.yahoo]
type = "yahoo"
intervals = ["1d", "5m"]              # daily history + intraday for the 1D/5D chart

[[assets]]
symbol = "EBS.VI"                     # Yahoo symbol (exchange suffix: .VI Vienna, .DE Xetra, ...)
type = "stock"                        # stock | etf | crypto | fx
provider = "yahoo"

[[assets]]
symbol = "BTC"
provider_symbol = "BTC-EUR"           # when the provider's symbol differs from what you want to see
type = "crypto"
```

Instead of editing the file you can maintain the assets in the viewer: press `e`
(see [Edit assets](#edit-assets-e)). Both ways can be mixed.

### Holdings and values

Give an asset a `holdings` line to see what your position is worth:

```toml
[general]
base_currency = "EUR"                 # default; values and the total are shown in it

[[assets]]
symbol = "GOOG"
type = "stock"
holdings = 10                         # 10 shares; fractions are fine (0.25 BTC)
```

* **Value** = holdings × current price. Prices stay in their trading currency
  (`183.45 USD`); only the value is converted to the base currency
  (`10 × 183.45 USD = 1,702.10 EUR`).
* **Conversion** uses the fx pairs in your config, read from the cache: `EURUSD`
  (divide) or `USDEUR` (multiply). There are no cross rates through a third currency.
  London prices quoted in pence (`GBp`/`GBX`) count as GBP / 100.
* **No pair for a currency** (e.g. JPY without `EURJPY`): the value shows `?`, the
  detail line says which pair is missing, and the asset is left out of the total.
  CSV assets need a `currency` (asset or provider option) to get a value.
* **FX holdings** are units of the base currency of the pair: `EURCHF` with
  `holdings = 1000` means 1000 EUR, worth 1000 × rate in CHF.
* No `holdings` = watch only: the value column shows `-`.
* Holdings live in the config only; the cache is unchanged. Cost basis, profit / loss
  and transactions are not part of 0.4.0.

### FX pairs

FX comes from Yahoo too (ticker `<BASE><QUOTE>=X`); no extra provider or API key.
The example config contains EURUSD, EURCHF and EURGBP. `asset_vwr --init` never
overwrites an existing config, so paste the entries into yours:

```toml
[[assets]]
symbol = "EURUSD"
provider_symbol = "EURUSD=X"
name = "Euro / US Dollar"
type = "fx"
currency = "USD"
provider = "yahoo"

[[assets]]
symbol = "EURCHF"
provider_symbol = "EURCHF=X"
name = "Euro / Swiss Franc"
type = "fx"
currency = "CHF"
provider = "yahoo"

[[assets]]
symbol = "EURGBP"
provider_symbol = "EURGBP=X"
name = "Euro / British Pound"
type = "fx"
currency = "GBP"
provider = "yahoo"
```

* Price = quote currency per 1 unit of base: EURUSD 1.08 means 1 EUR = 1.08 USD.
  Rising = the euro gets stronger.
* FX prices show 4 decimals. Override per asset with `decimals = 2` (e.g. for JPY pairs).
* Yahoo reports no FX volume, so the Volume column shows `-`.
* FX trades around the clock on weekdays (about Sun 22:00 to Fri 22:00 UTC). The 1D
  scope is the current UTC day; on weekends the data age shows Friday's last bar.

### Your own data (CSV files)

For assets no online provider has (a fund, a private holding, a property value), put
daily values into a CSV file per asset and add a `csv` provider:

```toml
[providers.csv]
type = "csv"
[providers.csv.options]
dir = "~/.config/asset_vwr/data"      # <symbol>.csv per asset

[[assets]]
symbol = "MYFUND"                     # reads ~/.config/asset_vwr/data/MYFUND.csv
name = "My fund"
type = "etf"
provider = "csv"
```

```csv
date,open,high,low,close,volume
2026-01-02,100.00,101.20,99.50,100.80,12000
```

Only `date` (`YYYY-MM-DD`) and `close` are required; Excel exports with `;` and
decimal comma work as they are. Load them with `asset_vwr-collect -p csv` (or any
normal run). Daily data only, no live prices, no `.xlsx`. Format, options, example
files and a full list of what it can and cannot do:
[docs/PROVIDERS.md, "CSV files"](docs/PROVIDERS.md#built-in-csv-files-type--csv).

Show the locations in use: `asset_vwr --paths`.

Locations (XDG): config `~/.config/asset_vwr/config.toml` (override with `-c` or
`$ASSET_VWR_CONFIG`), cache `~/.cache/asset_vwr/cache.sqlite` (override with
`[general] cache_path`). `$XDG_CONFIG_HOME` / `$XDG_CACHE_HOME` are honoured.

## 4. Collect data

```bash
asset_vwr-collect -v                  # first run backfills (10 y daily, ~60 d of 5-minute bars)
asset_vwr-collect                     # later runs fetch only new data
```

Options: `-p NAME` only this provider (repeatable), `-a SYMBOL` only this asset
(repeatable), `--full` re-fetch the whole backfill window (e.g. after a stock
split), `-v` verbose, `-q` errors only.
Exit codes: `0` ok (also when skipped because another run holds the lock),
`1` at least one fetch failed, `2` config error (also an unknown `-p` / `-a` name).

### Partial runs

Fetch just what you need without spending requests on the whole watch-list:

```bash
asset_vwr-collect -p yahoo             # one provider
asset_vwr-collect -a BTC               # one asset (config symbol, case-insensitive)
asset_vwr-collect -a BTC -a EBS.VI     # several assets
asset_vwr-collect -a EURUSD            # one FX pair (config symbol, not EURUSD=X)
asset_vwr-collect -p yahoo -a BTC      # both given: both must match
asset_vwr-collect -a EBS.VI --full     # re-fetch one asset's full history, e.g. after a split
asset_vwr-collect -p csv               # only your CSV files (see "Your own data")
asset_vwr-collect -p csv -a MYFUND -v  # one CSV file, with a log line per file
```

`-a` matches the `symbol` from the config (`BTC`), not `provider_symbol`
(`BTC-EUR`). If the same symbol is configured for two providers, `-a` fetches
it from both; add `-p` to pick one. Disabled providers (`enabled = false`) stay
skipped, with a warning. The info pop-up (`i`) marks a provider's last run as
*partial* when it touched only some of its assets.

### cron

```cron
# every 5 minutes on weekdays during European/US market hours, plus hourly otherwise
*/5 7-22 * * 1-5  /home/me/asset_vwr/.venv/bin/asset_vwr-collect -q >> /home/me/.cache/asset_vwr/collect.log 2>&1
0   *    * * *    /home/me/asset_vwr/.venv/bin/asset_vwr-collect -q >> /home/me/.cache/asset_vwr/collect.log 2>&1
```

Overlapping runs are prevented by a lock file (`cache.lock` next to the cache;
not on Windows, see [Windows](#windows)).
Be gentle: Yahoo rate-limits aggressive clients; every 5 minutes for a
watch-list of a few dozen symbols is fine.

## 5. Use the viewer

```bash
asset_vwr
```

| Key            | Action                                                          |
|----------------|-----------------------------------------------------------------|
| `↑` `↓` / `k` `j` | select asset (works whichever pane has focus)                |
| `PgUp` `PgDn`  | move the selection one page                                     |
| `Home` `End`   | first / last asset                                              |
| `Space`        | toggle detail view: table ↔ chart                               |
| `Tab` / `Shift+Tab` | move focus between the left and the right pane             |
| `+` / `-`      | widen / narrow the time scope: 1D 5D 1M YTD 6M 1Y 5Y MAX        |
| `s`            | sort the list: config order → A–Z → best → worst → value → config order |
| `p`            | privacy: mask holdings, values and the total (`•••`)            |
| `x`            | exclude the selected asset from the total, or include it again (this session only) |
| `X`            | include all excluded assets again                               |
| `l`            | list shows the symbol or the name (also: click the column header; no footer hint) |
| `/`            | filter the list by symbol or name; `Enter` back, `Esc` clears   |
| `i`            | setup / info pop-up (`i`, `Esc` or `q` closes it)               |
| `n`            | news: web search for the selected asset in your browser (see below) |
| `r`            | refresh (re-read the cache)                                     |
| `f`            | fetch the selected asset now (runs `asset_vwr-collect -a SYMBOL`, shows its output) |
| `F`            | fetch all assets now (asks first; runs `asset_vwr-collect`)     |
| `e`            | edit screen: add, delete, modify and reorder the assets in `config.toml` |
| `t`            | toggle real-time mode (re-read the cache every `realtime_interval` s; no footer hint) |
| `Ctrl+P`       | Textual command palette (theme, maximize pane, keys, screenshot, quit); a theme you pick is saved as `[ui] theme` |
| `Esc`          | restore a maximized pane                                        |
| `q`            | quit                                                            |

**Footer and mouse** (0.5.1): the footer shows the main keys; `+,- Scope` and
`f,F Fetch (all)` each stand for two keys. Every hint can be clicked:

* `+,- Scope` steps to the next scope and wraps from MAX back to 1D
  (the `+` / `-` keys stop at the ends).
* `f,F Fetch (all)` opens a small pop-up: **Selected**, **All** or **Cancel**
  (`All` starts at once, without the extra y/n of `F`).
* `x,X Exclude` excludes or includes the selected asset, like `x` (0.5.4).
* `^p palette` (far right) opens the command palette.

All hints fit in about 136 columns; on narrower terminals the right-most ones
(Info, Edit, …) are cut off first, but their keys still work.

**Exclude from the total** (`x`, 0.5.4): to see the portfolio without, say, Bitcoin,
select it and press `x`. Its Value cell shows `excl.` and its Share `-`; its own % stays.
The total, the total change and the other shares then count only the included assets, so
the total is the sum of the Value cells that still show a number. The top bar shows a
short `excluded` hint (also in privacy mode), and the detail pane shows
**EXCLUDED FROM TOTAL** above the asset, with its real value. `x` again or `X` (all)
counts it again. Exclusions last for this session only (never written to the config),
survive refresh and fetch, and are dropped when the asset is deleted or renamed in the
edit screen. Sort by value keeps the real value, so the list does not reorder.

One **time scope** applies everywhere: the % next to each asset in the list,
the scope table marker, and the chart all use it, and it stays when you switch
between table and chart. The list title shows it (`Assets · 1M`).

**Sorting** (`s`): *best* / *worst* sort by the Chg % of the current scope, so
changing the scope re-sorts; assets without data go last. The selection stays
on the same asset, and the filter and the sort combine. The list title shows the
mode (`Assets · 1M · best`).
*value/share* sorts by value in the base currency, largest first (the share gives the
same order); then assets whose value
cannot be converted, then assets without holdings. Start-up order: `[ui] default_sort`.

**Left pane:** a header row (`Symbol  1D %  Value  Share`; the % header follows the
scope) and per asset: symbol, Chg % and — when any asset has holdings — the value in
the base currency and its **share** of the portfolio total (`15.3%`, `<0.1%` for tiny
positions, `?` if not convertible, `-` without holdings). Shares are relative to the
total in the top bar, so they add up to 100 % of the converted positions. The pane width is computed **once at startup** from the content
(full symbols, the widest value plus room to grow), at least 28 cells (22 of content),
at most 40 % of the terminal, and
stays fixed for the session — `r`, real-time and sorting never change it. A value that
outgrows its column switches to the short form (`1.2M`). `[ui] list_width = 50` sets a
fixed width instead.

**Theme** (0.5.3): `[ui] theme = "textual-dark"` is the theme at startup. Picking a
theme in the command palette (`Ctrl+P`, "Change theme") writes it to `[ui] theme` in
`config.toml` at once (comments kept, previous file as `config.toml.bak`).

**Symbol or name** (0.5.2, `l` or a click on the column header): handy when the
symbols are ISINs. Name mode shows the `name` from the config, else the name the
provider reported (cached), else the symbol, capped at `[ui] name_width` characters
(default 16; a longer name ends with `…`). The header then reads `Name`, sort A–Z
follows the names, and the pane is sized again for the new column. The detail title
always shows symbol and name; the filter (`/`) matches both. Start in name mode with
`[ui] list_label = "name"`; `l` does not change the config.

**Detail pane, table view:** about the selected asset only.
The block at the top shows name, type, exchange, currency and provider; the price
with Chg % and data age; the position (`10 × 183.45 USD = 1,834.50 USD ≈ 1,702.10 EUR
· 15.3% of portfolio`); and the fx rate used when the value was converted
(`FX EURUSD 1.0778`). Below it, the **scope table** lists every scope with Ref, Change,
Chg %, High, Low, Volume, **Value** and **Value chg**:

* *Value* = your **current** holdings × the scope's reference price, in the base
  currency at **today's** fx rate — "what my position would have been worth then".
  It is a snapshot, not a history of your trades (there is none).
* *Value chg* = today's value − that value.
* Not convertible: `?`; no holdings: `-`.

**Privacy** (`p`): masks holdings, values, shares, the position line, Value and
Value chg and the total as `•••`, e.g. for screen
sharing; prices and % stay visible and the top bar shows `private`.
`[ui] start_private = true` starts masked.

**Focus:** the right (detail) pane has the focus at start-up; `Tab` switches
panes. The focused pane has the highlighted border, and the command palette's
*Maximize* (`Ctrl+P`) maximizes it — `Esc` restores.

The **top bar** shows scope, real-time state, data age, the time of the last
cache read and — when holdings are configured — the portfolio total
(`total 123,456 EUR`, plus `(2 excl.)` for assets without a conversion) and its change
over the scope (`+10,000 EUR (+7.0%) 5D`, green / red; `+`/`-` change it) on the left.
The change is the sum of the table's *Value chg*: current holdings × the scope's
reference price at today's fx rate, so it shows price moves, not profit and loss;
assets without a reference price are left out (`(1 excl.)`). Then,
and the program version on the right.

"Refresh" and "real-time" only re-read the cache. Data is as fresh as the last
collector run — the top bar shows the data age. The **info pop-up** (`i`) shows
the version and copyright, the config and cache paths, what is configured (providers, intervals,
asset types) and the result of the last collector run per provider; it scrolls
if it gets long. `asset_vwr --paths` prints the paths, too.

### News (`n`)

`n` opens a web search for the selected asset in your default browser, e.g.
`Erste Group EBS.VI news current price` on Google. The viewer itself still
sends nothing over the network; only your browser does. Configure it in `[ui]`:

```toml
news_url   = "https://www.google.com/search?q={query}"   # default; must contain {query}
news_query = "{name} {symbol} news current price"         # {name} {symbol} {provider_symbol} {type}
# e.g. news_url = "https://duckduckgo.com/?q={query}"
```

`{name}` is the config `name`, else the name from the provider; it is left out
if empty or equal to the symbol.

| Where                     | What happens                                                |
|---------------------------|-------------------------------------------------------------|
| Windows, macOS            | opens the default browser                                   |
| Linux desktop (`$DISPLAY` or `$WAYLAND_DISPLAY` set) | opens the default browser (`xdg-open`) |
| WSL, `$BROWSER` not set   | opens the Windows default browser (`rundll32.exe url.dll,FileProtocolHandler`) |
| Linux with `$BROWSER` set, no desktop (or WSL) | runs `$BROWSER` (arguments and `%s` allowed); the TUI is suspended while it runs, so console browsers (lynx, w3m) work too |
| SSH / no desktop / no browser found | pop-up *No browser configured* with the URL to copy & paste |

In the pop-up, the URL is also copied to the clipboard via OSC 52 (works in many
terminals, also over SSH, e.g. kitty, WezTerm, Windows Terminal; tmux needs
`set -g set-clipboard on`). If it doesn't, select the URL with the mouse
(Shift+drag in most terminals).

**WSL:** works without setup: `n` opens your Windows default browser via
`rundll32.exe url.dll,FileProtocolHandler` (part of Windows), with or without WSLg.

* With WSL interop disabled, `rundll32.exe` cannot start: with WSLg `xdg-open` is
  used (needs a Linux browser inside WSL), otherwise the pop-up appears.
* (`wslview` from wslu would also work, but wslu is GPL-3.0 and its repository is
  archived since 2025-03-01, so it is not recommended here.)

### Edit assets (`e`)

`e` opens a full-size screen on the asset selected in the viewer: the assets on the
left sorted A–Z by symbol (`o` switches to config order), a form with
all asset fields on the right (symbol, name, type, provider, provider symbol,
currency, holdings, decimals). Nothing is written until you save.

| Key (edit screen) | Action                                                       |
|-------------------|--------------------------------------------------------------|
| `↑` `↓`           | select an asset                                              |
| `Enter`           | edit it in the form (`Tab` moves between the fields)         |
| `a`               | add an asset after the selected one                          |
| `d`               | delete the selected asset (asks first)                       |
| `o`               | list A–Z by symbol (default) or in config order               |
| `Shift+↑` `Shift+↓` | move the selected asset (this is the list's *config* order; only in config order) |
| `Ctrl+S`          | check and save `config.toml`, back to the viewer             |
| `Esc`             | from the form back to the list; in the list close (asks if there are unsaved changes) |

* **Saving** keeps your comments and layout; only changed fields are rewritten,
  an emptied optional field is removed. The previous file is kept as
  `config.toml.bak`. If the file was changed on disk while the screen was open (by
  hand, in another editor), the save is refused — close the screen and open it again.
* **Checks:** symbol required and unique per provider, a 3-letter currency, fx pairs
  need a currency, holdings a number ≥ 0 (`0,25` works too), decimals 0..10; then the
  same validation as on start-up. For `csv` assets a missing file is a warning only.
* **New or renamed assets:** after saving you are asked *Fetch now?* — that also shows
  at once whether the symbol works.
* **Delete** removes the asset from the config only; its cached data stays (add it again
  and the history is back). **Rename** leaves the history under the old symbol; the new
  symbol starts empty.
* Comment lines *between* assets (such as `# FX pairs ...`) keep their position in the
  list when you move or delete assets; the comment block after the last asset stays at
  the end of the file.
* Privacy mode (`p`) does not apply here: holdings are shown as numbers.
* Providers, `[general]` and `[ui]` are not edited here — edit the file for those.
* Assets written as an inline array (`assets = [{ ... }]`) cannot be edited here;
  use `[[assets]]` tables.

### Fetch from the viewer (`f`, `F`)

The viewer itself never contacts a data provider. `f` and `F` start the collector
— the same `asset_vwr-collect` cron runs — as a separate process with `-v`, and show
its output live in a pop-up together with the result (ok / a fetch failed / config
error / skipped because another run is active). When it ends the viewer re-reads the
cache. Closing the pop-up leaves the run going (top bar: `fetching …`); `f` reopens
it. One run at a time. Quitting the viewer stops a running fetch.

The collector is found in this order:

1. `[general] collector_cmd` in the config, e.g. for the `.pyz`:
   `collector_cmd = ["/path/to/.venv/bin/python", "/path/to/asset_vwr.pyz", "collect"]`
2. `asset_vwr-collect` next to the Python that runs the viewer (the venv's `bin/`,
   on Windows `Scripts\`)
3. `asset_vwr-collect` on `PATH`

If none is found, `f` / `F` say *collector not available* (e.g. on a viewer-only machine).

## 6. Portable `.pyz` executable

A [zipapp](https://docs.python.org/3/library/zipapp.html) bundles the code and
its pure-Python dependencies into one file that runs with any Python ≥ 3.9 —
no venv or pip on the target machine.

**Limitation:** zipapps cannot load compiled extensions (`.so`). The viewer's
dependencies are all pure Python, so the **viewer is fully portable**. The
yfinance provider needs pandas/numpy (compiled), so the **collector inside the
.pyz needs an interpreter that has `yfinance` installed** (e.g. the venv's).

Build (on any Linux box with Python ≥ 3.9 and internet; run from the repo root):

```bash
rm -rf build/pyz dist && mkdir -p dist
python3 -m pip install --target build/pyz --no-binary tomli \
    "textual>=1.0" "textual-plotext>=1.0" "plotext>=5.2.8,<6" "tomli>=1.1" "tomlkit>=0.12"
python3 -m pip install --target build/pyz --no-deps .
rm -rf build/pyz/bin build/pyz/*.dist-info
find build/pyz -name __pycache__ -prune -exec rm -rf {} +
find build/pyz -name '*.so'            # must print nothing
python3 -m zipapp build/pyz -m "asset_vwr.__main__:main" \
    -p "/usr/bin/env python3" -c -o dist/asset_vwr.pyz
```

Notes on the build:

* `tomli` is listed unconditionally so the archive also works on 3.9/3.10 when
  built on 3.11+. `--no-binary tomli` avoids its mypyc-compiled wheel.
* If the `find … '*.so'` check prints anything, a dependency came in as a
  compiled wheel; add it to `--no-binary`.

Run it:

```bash
./dist/asset_vwr.pyz                          # viewer (uses /usr/bin/env python3)
python3.9 dist/asset_vwr.pyz --init           # pick an interpreter explicitly (RHEL 8)
/path/to/.venv/bin/python dist/asset_vwr.pyz collect -v   # collector, yfinance from that venv
```

The resulting file is about 2.6 MB. Copy it to `~/bin/asset_vwr` to use it
like a normal command.

## 7. Development

```bash
source .venv/bin/activate
pip install -e ".[dev]"
pytest -q
```

Tests use a fake provider (`tests/fakeprov.py`) — they do not touch the network.
UI tests drive Textual headlessly via `App.run_test()`.
Read [AGENTS.md](AGENTS.md) before changing code (conventions, constraints).

## 8. Caveats

* `yfinance` is an unofficial client of Yahoo's web endpoints. No SLA, it can
  break when Yahoo changes things, and its terms limit use to personal/research
  purposes. The pluggable provider design exists so it can be replaced.
* Intraday history from Yahoo is short (5-minute bars ≈ 60 days). The cache
  accumulates, so intraday history grows as long as the collector runs.
* Prices are adjusted for splits/dividends. After a split, run
  `asset_vwr-collect --full` to rewrite the history.
* Not investment advice; data may be delayed or wrong.

## License


SPDX-FileCopyrightText: © 2026 Javor Evstatiev <javor.evstatiev@3pplus.at>

SPDX-License-Identifier: BSD-3-Clause
