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
