"""Holdings, values and the portfolio total (D-032 ... D-035).

Pure functions over config assets and the ``Stats`` the viewer already computed
from the cache. No provider or network imports (D-003); nothing is stored in the
cache, holdings come from the config only (D-032).

* value = holdings x current price, in the asset's trading currency (``native``),
  converted to the base currency (``base_value``) with the configured FX pairs.
* Prices are never converted; only values are (D-033).
* Conversion uses one configured pair, direct or inverse; no cross rates (D-034).
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from .models import Asset

DEFAULT_BASE_CURRENCY = "EUR"

# Quotes in a minor unit: (major currency, factor). Yahoo uses GBp/GBX for London
# listings (pence), ZAc for Johannesburg (cents), ILA for Tel Aviv (agorot).
MINOR_UNITS = {"GBp": ("GBP", 0.01), "GBX": ("GBP", 0.01), "ZAc": ("ZAR", 0.01),
               "ILA": ("ILS", 0.01)}

_PAIR = re.compile(r"^([A-Za-z]{3})[/_-]?([A-Za-z]{3})(=X)?$")


def fx_pair(asset: Asset) -> Optional[Tuple[str, str]]:
    """(base, quote) of an fx asset from its symbol or provider symbol, e.g. EURCHF=X."""
    for s in (asset.symbol, asset.provider_symbol):
        m = _PAIR.match(s or "")
        if m:
            return m.group(1).upper(), m.group(2).upper()
    return None


def normalize_currency(code: str) -> Tuple[str, float]:
    """Major currency code and the factor to it: 'GBp' -> ('GBP', 0.01), 'usd' -> ('USD', 1)."""
    if code in MINOR_UNITS:
        return MINOR_UNITS[code]
    return code.upper(), 1.0


def build_rates(assets: Sequence[Asset], prices: Dict[int, Optional[float]]
                ) -> Dict[Tuple[str, str], float]:
    """{(base, quote): price} of the configured fx pairs with a cached price.

    ``prices`` maps the index into ``assets`` to the current price. The first
    configured asset wins when a pair is listed twice.
    """
    rates: Dict[Tuple[str, str], float] = {}
    for i, a in enumerate(assets):
        if a.type != "fx":
            continue
        pair = fx_pair(a)
        p = prices.get(i)
        if pair and p and pair not in rates:
            rates[pair] = p
    return rates


def convert(amount: float, currency: str, base: str,
            rates: Dict[Tuple[str, str], float]) -> Optional[float]:
    """``amount`` in ``currency`` -> ``base``. None if no direct or inverse pair is configured."""
    cur, factor = normalize_currency(currency)
    amount *= factor
    if cur == base:
        return amount
    r = rates.get((base, cur))          # EURUSD 1.08: 1 EUR = 1.08 USD -> USD / 1.08
    if r:
        return amount / r
    r = rates.get((cur, base))          # USDEUR 0.93: 1 USD = 0.93 EUR -> USD * 0.93
    if r:
        return amount * r
    return None


@dataclass
class Value:
    holdings: float
    price: Optional[float]               # current price, trading currency
    currency: str                        # trading currency as reported ("" = unknown)
    native: Optional[float]              # holdings x price, trading currency
    base_value: Optional[float]          # in the base currency; None = not convertible
    reason: str = ""                     # why base_value is None, for the detail title


def asset_value(asset: Asset, price: Optional[float], currency: str, base: str,
                rates: Dict[Tuple[str, str], float]) -> Optional[Value]:
    """Value of ``asset``; None when the asset has no holdings configured."""
    if asset.holdings is None:
        return None
    h = asset.holdings
    if price is None:
        return Value(h, None, currency, None, None, "no price")
    native = h * price
    if not currency:
        return Value(h, price, currency, native, None, "no currency")
    bv = convert(native, currency, base, rates)
    reason = "" if bv is not None else f"no {base}{normalize_currency(currency)[0]} pair"
    return Value(h, price, currency, native, bv, reason)


def total(values: Iterable[Optional[Value]]) -> Tuple[Optional[float], int]:
    """(sum of base values, number of assets with holdings left out). Sum None if no holdings."""
    s = 0.0
    held = excluded = 0
    for v in values:
        if v is None:
            continue
        held += 1
        if v.base_value is None:
            excluded += 1
        else:
            s += v.base_value
    return (s if held else None), excluded


def without(values: Dict[int, Optional[Value]], skip: Iterable[int]
            ) -> Dict[int, Optional[Value]]:
    """``values`` without the indices in ``skip``: the assets excluded from the total with
    'x' (D-060). ``total``, ``share`` and ``total_change`` then see the included assets only,
    so the total is the sum of the value cells that still show a number."""
    skip = set(skip)
    return {i: v for i, v in values.items() if i not in skip}


def share(v: Optional[Value], tot: Optional[float]) -> Optional[float]:
    """Percent of the portfolio total (D-039); None without a base value or a total."""
    if v is None or v.base_value is None or not tot:
        return None
    return v.base_value / tot * 100.0


def rate_used(currency: str, base: str, rates: Dict[Tuple[str, str], float]
              ) -> Optional[Tuple[str, float]]:
    """The pair ``convert`` uses for ``currency`` -> ``base``, e.g. ('EURUSD', 1.0778).

    None if no conversion is needed (same currency) or possible.
    """
    cur = normalize_currency(currency)[0]
    if not cur or cur == base:
        return None
    for pair in ((base, cur), (cur, base)):
        if rates.get(pair):
            return pair[0] + pair[1], rates[pair]
    return None


def scope_value(v: Optional[Value], ref: Optional[float], base: str,
                rates: Dict[Tuple[str, str], float]) -> Optional[float]:
    """Current holdings x scope reference price, in the base currency at today's rate (D-041)."""
    if v is None or v.base_value is None or ref is None or not v.currency:
        return None
    return convert(v.holdings * ref, v.currency, base, rates)


def total_change(values: Dict[int, Optional[Value]], refs: Dict[int, Optional[float]],
                 base: str, rates: Dict[Tuple[str, str], float]
                 ) -> Tuple[Optional[float], Optional[float], int]:
    """Change of the portfolio total over the scope (D-056): sum over the assets with a
    value of value now - ``scope_value`` (current holdings x scope reference price, today's
    fx, as in the table's "Value chg", D-042). Returns ``(change, start total, excluded)``;
    ``excluded`` counts held assets without a value or without a reference price.
    ``(None, None, n)`` when no asset can be counted."""
    diff, start, excluded, counted = 0.0, 0.0, 0, 0
    for i, v in values.items():
        if v is None:
            continue
        s = scope_value(v, refs.get(i), base, rates)
        if s is None or v.base_value is None:
            excluded += 1
            continue
        diff += v.base_value - s
        start += s
        counted += 1
    if not counted:
        return None, None, excluded
    return diff, start, excluded


def value_sort_key(v: Optional[Value], i: int) -> Tuple[int, float, int]:
    """Largest base value first, then holdings without a value, then no holdings (D-035)."""
    if v is None:
        return (2, 0.0, i)
    if v.base_value is None:
        return (1, 0.0, i)
    return (0, -v.base_value, i)


# ------------------------------------------------------------------ format
PRIVATE = "•••"


def fmt_holdings(h: float) -> str:
    """10 -> '10', 0.25 -> '0.25', 1234.5 -> '1,234.5' (up to 8 decimals)."""
    if float(h).is_integer():
        return f"{int(h):,}"
    return f"{h:,.8f}".rstrip("0").rstrip(".")


def fmt_value(v: Optional[float]) -> str:
    """Whole units with separators: 1702.1 -> '1,702'."""
    return "-" if v is None else f"{v:,.0f}"


def fmt_value_compact(v: float) -> str:
    """Short form for a value that outgrew its list column: 1234567 -> '1.2M'."""
    for unit, div in (("T", 1e12), ("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if abs(v) >= div:
            return f"{v / div:.1f}{unit}"
    return f"{v:.0f}"


def fmt_share(pct: Optional[float]) -> str:
    """15.27 -> '15.3%', 0.01 -> '<0.1%', None -> '-'."""
    if pct is None:
        return "-"
    if 0 < pct < 0.05:
        return "<0.1%"
    return f"{pct:.1f}%"


def fmt_signed_value(v: Optional[float]) -> str:
    """Value change with sign: 1240.4 -> '+1,240', -3 -> '-3'."""
    return "-" if v is None else f"{v:+,.0f}"


def fit_value(v: Optional[float], width: int) -> str:
    """List cell: full number if it fits ``width``, else the compact form."""
    s = fmt_value(v)
    if v is None or len(s) <= width:
        return s
    return fmt_value_compact(v)


# ------------------------------------------------------------- list width
PCT_WIDTH = 8                 # "-100.00%"
SHARE_WIDTH = 6               # "100.0%"
LIST_MIN_WIDTH = 24           # same as the old CSS min-width; lower bound of [ui] list_width
LIST_AUTO_MIN_WIDTH = 28      # sized pane: at least 22 columns of content (D-057)
LIST_MAX_SHARE = 0.4          # at most 40 % of the terminal (D-036)
_CHROME = 6                   # pane border (2) + ListItem padding (2) + scrollbar (2)


@dataclass
class ListLayout:
    width: int                # outer pane width in cells
    symbol: int               # symbol column
    value: int                # value column (0 = no value / share columns)


def fit_label(text: str, width: int) -> str:
    """Cap a list label at ``width`` characters; a longer one ends with "…" (D-054)."""
    text = " ".join(text.split())           # no newlines / runs of blanks from providers
    return text if len(text) <= width else text[:max(1, width - 1)].rstrip() + "…"


def list_layout(symbols: List[str], values: List[Optional[float]], terminal_width: int,
                fixed: Optional[int] = None) -> ListLayout:
    """Width of the left pane, computed at startup (D-036), after a save (D-050) and when
    the label switches between symbol and name (D-054).

    Content: full label (``symbols``: the symbols or the capped names), Chg %, and (if any asset has holdings) the value column
    with room for two more characters (one digit and a separator) and the share
    column (D-039). ``fixed`` is ``[ui] list_width``: it sets the width and the
    columns are fitted into it.
    """
    sym_w = max([len(s) for s in symbols] + [6])
    has_values = any(v is not None for v in values)
    val_w = 0
    if has_values:
        val_w = max([len(fmt_value(v)) for v in values if v is not None] + [3]) + 2
    extra = 1 + val_w + 1 + SHARE_WIDTH            # " value share"
    need = _CHROME + sym_w + 1 + PCT_WIDTH + (extra if has_values else 0)
    if fixed:
        width = max(LIST_MIN_WIDTH, fixed)
    else:
        cap = max(LIST_MIN_WIDTH, int(terminal_width * LIST_MAX_SHARE)) if terminal_width else need
        width = max(LIST_AUTO_MIN_WIDTH, min(need, cap))
    inner = width - _CHROME
    if has_values:
        # keep the value column as wide as possible; the symbol gives way first (min 4)
        fixed_cols = 1 + PCT_WIDTH + 1 + 1 + SHARE_WIDTH
        val_w = max(5, min(val_w, inner - fixed_cols - 4))
        sym_w = max(4, inner - fixed_cols - val_w)
    else:
        sym_w = max(4, inner - 1 - PCT_WIDTH)
    return ListLayout(width, sym_w, val_w)


def list_header(lay: ListLayout, scope: str, label: str = "Symbol") -> str:
    """Column header above the list, aligned with the rows (D-040). ``label`` is
    "Symbol" or "Name" (D-054)."""
    sw = lay.symbol
    h = f"{label:<{sw}.{sw}} {scope + ' %':>{PCT_WIDTH}}"
    if lay.value:
        h += f" {'Value':>{lay.value}} {'Share':>{SHARE_WIDTH}}"
    return h
