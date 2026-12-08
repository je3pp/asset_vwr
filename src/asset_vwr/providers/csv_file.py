"""CSV file provider: daily bars from local CSV files you maintain (D-030).

For assets that no online provider covers (a fund, a private holding, a property
valuation, ...). Stdlib only (``csv``); no network. See docs/PROVIDERS.md, "CSV files".

Config::

    [providers.csv]
    type = "csv"
    intervals = ["1d"]                    # daily only
    [providers.csv.options]
    dir = "~/.config/asset_vwr/data"      # one file per asset: <provider_symbol>.csv
    # delimiter = "auto"                  # "auto" (default), "," or ";"
    # decimal = "auto"                    # "auto" (default): "," if the file uses ";", else "."
    # currency = "EUR"                    # default currency for all assets of this provider

File format: a header row, then one row per day. Column names are case-insensitive,
any order: ``date`` and ``close`` are required, ``open``, ``high``, ``low``, ``volume``
optional (other columns are ignored). Dates ``YYYY-MM-DD``. Empty lines and lines
starting with ``#`` are skipped. The same date twice: the last row wins.
"""
from __future__ import annotations

import calendar
import csv
import io
import os
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

from ..models import DAILY, Asset, Bar, Quote
from .base import Provider, ProviderError

REQUIRED = ("date", "close")
OPTIONAL = ("open", "high", "low", "volume")


def _parse_date(text: str) -> int:
    """``YYYY-MM-DD`` -> epoch of 00:00 UTC that day (D-009). Raises ValueError."""
    d = datetime.strptime(text.strip(), "%Y-%m-%d")
    return calendar.timegm((d.year, d.month, d.day, 0, 0, 0))


def _parse_num(text: str, decimal: str) -> Optional[float]:
    """Number or None for an empty cell. Strict on purpose: no thousands separators, and
    the other separator is an error (``1,5`` with decimal ".") instead of a silently
    wrong value."""
    t = text.strip()
    if not t:
        return None
    other = "," if decimal == "." else "."
    if other in t:
        raise ValueError(f"unexpected {other!r}")
    f = float(t.replace(",", ".") if decimal == "," else t)   # ValueError for junk
    if f != f or f in (float("inf"), float("-inf")):
        raise ValueError("not a finite number")
    return f


def _sniff_delimiter(header: str) -> str:
    """'auto': ';' if the header line contains more ';' than ',', else ','."""
    return ";" if header.count(";") > header.count(",") else ","


def parse_csv(text: str, symbol: str, source: str = "<csv>", delimiter: str = "auto",
              decimal: str = "auto") -> List[Bar]:
    """Parse CSV ``text`` into daily ``Bar`` objects for ``symbol``, sorted by date.

    Raises ProviderError with ``source`` and the line number on the first bad row, so
    a broken file is reported instead of being half-loaded.
    """
    # Keep the physical line numbers: skip comments/blank lines ourselves.
    lines = [(i, ln) for i, ln in enumerate(text.splitlines(), 1)
             if ln.strip() and not ln.lstrip().startswith("#")]
    if not lines:
        raise ProviderError(f"{source}: no header row (file is empty)")
    head_no, head = lines[0]
    delim = _sniff_delimiter(head) if delimiter == "auto" else delimiter
    if decimal == "auto":   # Excel convention: ';' files use the decimal comma
        decimal = "," if delim == ";" else "."
    if decimal == delim:
        raise ProviderError(f"{source}: decimal {decimal!r} and delimiter {delim!r} clash")
    header = [h.strip().lower().lstrip("\ufeff") for h in next(csv.reader([head], delimiter=delim))]
    missing = [c for c in REQUIRED if c not in header]
    if missing:
        raise ProviderError(f"{source}:{head_no}: missing column(s) {', '.join(missing)} "
                            f"(header: {', '.join(header)}; delimiter {delim!r})")
    col = {c: header.index(c) for c in REQUIRED + OPTIONAL if c in header}

    by_ts: Dict[int, Bar] = {}
    body = "\n".join(ln for _, ln in lines[1:])
    for (line_no, _), row in zip(lines[1:], csv.reader(io.StringIO(body), delimiter=delim)):
        def cell(name: str) -> str:
            i = col.get(name)
            return row[i] if i is not None and i < len(row) else ""
        try:
            ts = _parse_date(cell("date"))
        except ValueError:
            raise ProviderError(f"{source}:{line_no}: bad date {cell('date')!r} "
                                f"(expected YYYY-MM-DD)") from None
        vals: Dict[str, Optional[float]] = {}
        for name in ("close",) + OPTIONAL:
            try:
                vals[name] = _parse_num(cell(name), decimal)
            except ValueError:
                raise ProviderError(f"{source}:{line_no}: bad number in column {name}: "
                                    f"{cell(name)!r} (decimal {decimal!r})") from None
        if vals["close"] is None:
            raise ProviderError(f"{source}:{line_no}: close is empty")
        by_ts[ts] = Bar(symbol, DAILY, ts, vals["open"], vals["high"], vals["low"],
                        vals["close"], vals["volume"])
    return [by_ts[t] for t in sorted(by_ts)]


class CsvProvider(Provider):
    """Reads ``<dir>/<provider_symbol>.csv`` (or the asset's ``file`` option) per asset.

    Per-asset file names: ``[providers.csv.options] files = { MYFUND = "fund.csv" }``
    (relative to ``dir``, or absolute).
    """

    supported_intervals = (DAILY,)

    def __init__(self, name: str, options: Optional[Dict[str, Any]] = None):
        super().__init__(name, options)
        o = self.options
        if not o.get("dir"):
            raise ProviderError(f"provider {name}: option 'dir' (folder with the CSV files) "
                                f"is required")
        self.dir = Path(os.path.expandvars(str(o["dir"]))).expanduser()
        self.files: Dict[str, str] = {str(k): str(v) for k, v in dict(o.get("files", {})).items()}
        self.delimiter = str(o.get("delimiter", "auto"))
        if self.delimiter not in ("auto", ",", ";", "\t"):
            raise ProviderError(f"provider {name}: delimiter must be \"auto\", \",\", \";\" "
                                f"or \"\\t\"")
        self.decimal = str(o.get("decimal", "auto"))
        if self.decimal not in ("auto", ".", ","):
            raise ProviderError(f"provider {name}: decimal must be \"auto\", \".\" or \",\"")
        if self.decimal == "," and self.delimiter == ",":
            raise ProviderError(f"provider {name}: decimal \",\" needs delimiter \";\" "
                                f"(or \"auto\")")
        self.currency = str(o.get("currency", ""))

    def path_for(self, asset: Asset) -> Path:
        name = self.files.get(asset.symbol) or f"{asset.remote_symbol}.csv"
        p = Path(os.path.expandvars(name)).expanduser()
        return p if p.is_absolute() else self.dir / p

    def fetch_bars(self, asset: Asset, interval: str, start: Optional[datetime]) -> List[Bar]:
        if interval != DAILY:
            raise ProviderError(f"csv provider supports only '{DAILY}' bars; "
                                f"set intervals = [\"{DAILY}\"] for provider {self.name}")
        path = self.path_for(asset)
        try:
            with open(path, encoding="utf-8-sig", newline="") as fh:   # -sig: Excel BOM
                text = fh.read()
        except FileNotFoundError:
            raise ProviderError(f"file not found: {path}") from None
        except (OSError, UnicodeDecodeError) as exc:
            raise ProviderError(f"cannot read {path}: {exc} (save it as UTF-8 CSV)") from None
        bars = parse_csv(text, asset.symbol, str(path), self.delimiter, self.decimal)
        if start is not None:
            # incremental run: only rows from the collector's start date (upsert anyway)
            t0 = calendar.timegm((start.year, start.month, start.day, 0, 0, 0))
            bars = [b for b in bars if b.ts >= t0]
        return bars

    def fetch_quote(self, asset: Asset) -> Optional[Quote]:
        """No price feed; only the currency (and the config name) for display."""
        cur = asset.currency or self.currency
        return Quote(asset.symbol, currency=cur, name=asset.name) if cur else None
