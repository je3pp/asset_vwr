# Writing a data provider

A provider turns "give me bars for this asset since T" into a list of `Bar`
objects. The collector handles everything else: scheduling, incremental start
times, caching, error logging.

## Contract

```python
from asset_vwr.models import Asset, Bar, Quote, DAILY
from asset_vwr.providers.base import Provider, ProviderError

class MyProvider(Provider):
    supported_intervals = ("1d", "1h")

    def __init__(self, name, options=None):
        super().__init__(name, options)          # self.options = [providers.<name>.options]
        self.api_key = self.options.get("api_key", "")

    def fetch_bars(self, asset: Asset, interval: str, start):
        # start: timezone-aware UTC datetime, or None for the initial backfill
        try:
            rows = my_http_call(asset.remote_symbol, interval, start)
        except Exception as exc:
            raise ProviderError(str(exc)) from exc   # collector logs it and continues
        return [Bar(asset.symbol, interval, ts, o, h, l, c, v) for ts, o, h, l, c, v in rows]

    def fetch_quote(self, asset):                   # optional
        return Quote(asset.symbol, price=..., market_time=..., currency="EUR", name="...")
```

Rules:

* `Bar.symbol` = `asset.symbol` (the config id), **not** `asset.remote_symbol`.
* `ts` = UTC epoch seconds. Daily bars: 00:00 UTC of the trading date.
* Return bars from `start` (inclusive) to now. Overlaps are fine (upsert).
* Never return NaN for `close`; use `None` for missing open/high/low/volume.
* Raise `ProviderError` for expected failures. Don't sleep for minutes; if rate
  limited, fail fast — the next cron run retries.
* No threads. Be polite: throttle with an option like `request_delay`.
* Keep heavy imports (pandas, requests, …) inside the provider module — the
  viewer never imports providers.

## Registering

Built-in: add a line to `REGISTRY` in `src/asset_vwr/providers/__init__.py`:

```python
REGISTRY = {
    "yahoo": "asset_vwr.providers.yahoo:YahooProvider",
    "csv":   "asset_vwr.providers.csv_file:CsvProvider",
    "mine":  "asset_vwr.providers.mine:MyProvider",
}
```

Out-of-tree (no change to asset_vwr needed): put your module on `PYTHONPATH`
(or install it into the venv) and reference it by path:

```toml
[providers.mydata]
type = "mypkg.mymodule:MyProvider"
intervals = ["1d"]
[providers.mydata.options]
api_key = "..."

[[assets]]
symbol = "XYZ"
provider = "mydata"
```

## Checklist

* Unit tests with mocked responses (see `tests/test_yahoo.py`, `tests/fakeprov.py`).
* Document options in `config.example.toml` and the README.
* New dependencies: add an optional extra in `pyproject.toml`
  (`[project.optional-dependencies]`), the README setup table, and a decision entry.
* Planned: a `scraper` provider for sites without an API — same contract.
* A complete small built-in example: `src/asset_vwr/providers/csv_file.py` (below).

---

# Built-in: CSV files (`type = "csv"`)

For assets no online provider covers: you keep the daily values in a CSV file, the
collector loads it into the cache like any other provider's data, and the viewer
shows it like any other asset. No network, no API key, no extra library (D-030).

## Setup

```toml
[providers.csv]
type = "csv"
# intervals = ["1d"]                  # the default for type "csv"; daily only

[providers.csv.options]
dir = "~/.config/asset_vwr/data"      # folder with one file per asset
# delimiter = "auto"                  # "auto" (default), ",", ";" or "\t"
# decimal = "auto"                    # "auto" (default), "." or ","
# currency = "EUR"                    # default currency for the assets of this provider
# files = { MYFUND = "fund export.csv" }   # other file name for an asset

[[assets]]
symbol = "MYFUND"                     # reads <dir>/MYFUND.csv
name = "My fund"
type = "etf"
currency = "EUR"
provider = "csv"
```

| Option      | Default  | Meaning |
|-------------|----------|---------|
| `dir`       | required | Folder with the files. `~` and `$VARS` (`%VAR%` on Windows) are expanded. |
| `files`     | –        | Per-asset file name, `{ SYMBOL = "name.csv" }`, relative to `dir` or absolute. Without an entry: `<provider_symbol>.csv`, i.e. `<symbol>.csv` unless the asset sets `provider_symbol`. |
| `delimiter` | `auto`   | `auto` picks `;` if the header line has more `;` than `,`, else `,`. Or `,` / `;` / `"\t"`. |
| `decimal`   | `auto`   | `auto`: decimal comma for `;` files, decimal point otherwise (how Excel saves CSV). Or `.` / `,`. |
| `currency`  | –        | Shown for the assets of this provider; an asset's own `currency` wins. |

Run only this provider: `asset_vwr-collect -p csv` (one asset: `-p csv -a MYFUND`,
log every file: add `-v`). It also runs as part of every normal collector run.

## File format

```csv
# lines starting with '#' and empty lines are ignored
date,open,high,low,close,volume
2026-01-02,100.00,101.20,99.50,100.80,12000
2026-01-05,100.80,102.00,100.10,101.90,
```

Austrian/German Excel ("CSV (Trennzeichen-getrennt)") — works with the defaults:

```csv
Date;Close
2026-01-01;412000,50
2026-02-01;413250,00
```

* First non-comment line = header. Column names are case-insensitive, in any order.
* Required: `date` and `close`. Optional: `open`, `high`, `low`, `volume`. Other
  columns are ignored. An empty optional cell = no value (shown as `-`).
* `date` is `YYYY-MM-DD` (ISO). Other formats (`02.01.2026`) are an error. In Excel,
  format the date column as `JJJJ-MM-TT` / `YYYY-MM-DD` before saving.
* Numbers: no thousands separators. With decimal point, a `,` inside a number is an
  error (and vice versa), so a wrong setting fails loudly instead of loading wrong
  values.
* UTF-8, with or without BOM ("CSV UTF-8" in Excel).
* Rows in any order; the same date twice: the last row wins.
* One bad row fails the whole file. The error names file and line
  (`.../MYFUND.csv:17: bad date '17.01.2026' (expected YYYY-MM-DD)`); it is shown
  by the collector, stored in `fetch_log`, and visible in the info pop-up (`i`). The
  other assets are loaded normally.

## Example data

Two made-up example files ship with asset_vwr in `src/asset_vwr/examples/`:

| File            | Content                                         | Format |
|-----------------|-------------------------------------------------|--------|
| `DEMOFUND.csv`  | about one year of daily bars, all columns       | `,` and decimal point |
| `DEMOHOUSE.csv` | three years of monthly values, close only       | `;` and decimal comma |

Try them:

```bash
mkdir -p ~/.config/asset_vwr/data
cp src/asset_vwr/examples/*.csv ~/.config/asset_vwr/data/
# paste the commented [providers.csv] block and the two [[assets]] from
# config.example.toml (asset_vwr --print-config) into your config, then:
asset_vwr-collect -p csv -v
asset_vwr
```

Windows (PowerShell):

```powershell
mkdir $HOME\.config\asset_vwr\data -Force
copy src\asset_vwr\examples\*.csv $HOME\.config\asset_vwr\data\
```

## What it can do

* Track assets that no provider covers: funds without a ticker, private holdings,
  a property or a pension value, a savings plan.
* Daily history of any length; `close` alone is enough. Sparse data (weekly, monthly)
  works: the viewer simply connects the points.
* Update by editing the file: correct values, add new days. The next collector run
  replaces changed dates and adds new ones (idempotent, safe to run every time).
* Read Excel CSV exports with `;` and decimal comma without extra settings.
* Many assets in one folder, one file each; several `csv` provider instances with
  different folders if you like (`[providers.fund_exports]`, `type = "csv"`).

## What it cannot do

* **No intraday data.** The 1D and 5D scopes use daily bars. With sparse data
  (e.g. monthly) the 1D/5D chart has fewer than two points and shows
  *no cached data*; the 1D Chg % in the list is the change since the previous row.
* **No real-time or automatic updates.** The data is as fresh as your file; the data
  age in the top bar shows the date of the last row.
* **Rows deleted from a file stay in the cache** (the cache accumulates, D-006). To
  remove them, delete them from the cache, e.g.
  `sqlite3 ~/.cache/asset_vwr/cache.sqlite "DELETE FROM bars WHERE provider='csv' AND symbol='MYFUND'"`,
  then run `asset_vwr-collect -p csv -a MYFUND`.
* **No older history for an asset of another provider** (e.g. adding 1990s data to a
  Yahoo asset). Bars are stored per provider; that would need an import command
  (backlog).
* **No `.xlsx` files.** Save as CSV from Excel.
* **No currency conversion of prices, no splits or dividends.** Prices are shown exactly
  as in the file. With `holdings` (0.4.0) the *value* is converted to the base currency
  like for any other asset — this needs a `currency` on the asset or the provider;
  without one the value shows `?` and is left out of the total.
* **Asset `type`** must still be `stock`, `etf`, `crypto` or `fx`; it only affects
  display (decimals, volume column). Use `decimals = 0` for large values.
* Other date formats or time zones: dates are calendar days (00:00 UTC, D-009).
