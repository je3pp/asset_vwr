"""Edit the ``[[assets]]`` entries of config.toml from the viewer (D-044 ... D-048).

Pure functions, no Textual, no cache, no providers: ``ui/edit.py`` is the screen.

* ``read_rows``  config text -> one ``EditRow`` (form strings) per ``[[assets]]`` table.
* ``check_rows`` the edit screen's checks (D-047); ``render`` -> new config text;
  ``validate`` runs the result through ``parse_config`` like the viewer and collector do.
* ``save``       refuses when the file changed on disk, keeps ``.bak``, writes a temporary
  file and swaps it in (D-045).

Formatting (D-045): ``tomlkit`` keeps comments, blank lines and key order. Only fields
whose value changed are written; an emptied optional field removes its key. Comment and
blank lines *between* asset tables stay at their position in the list (the block after the
last asset stays at the end of the file); they do not move with a reordered asset.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import sys
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

import tomlkit
from tomlkit.items import AoT

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - exercised on 3.9/3.10
    import tomli as tomllib

from .config import ConfigError, parse_config
from .models import ASSET_TYPES
from .paths import csv_file_path

# Form fields in the order they are shown and written for a new asset.
FIELDS = ("symbol", "name", "type", "provider", "provider_symbol", "currency",
          "holdings", "decimals")
LABELS = {"symbol": "Symbol", "name": "Name", "type": "Type", "provider": "Provider",
          "provider_symbol": "Provider symbol", "currency": "Currency",
          "holdings": "Holdings", "decimals": "Decimals"}
CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")


class EditError(Exception):
    """The config cannot be edited (e.g. assets written as an inline array)."""


class ConflictError(EditError):
    """config.toml changed on disk since the edit screen read it (D-045)."""


@dataclass
class EditRow:
    """One asset as form strings. ``orig``: index of its ``[[assets]]`` table, None = new."""

    symbol: str = ""
    name: str = ""
    type: str = "stock"
    provider: str = ""
    provider_symbol: str = ""
    currency: str = ""
    holdings: str = ""
    decimals: str = ""
    orig: Optional[int] = None
    orig_symbol: str = ""            # symbol when read; differs after a rename (D-048)

    def values(self) -> Dict[str, str]:
        return {f: getattr(self, f) for f in FIELDS}

    def copy(self) -> "EditRow":
        return EditRow(**{f.name: getattr(self, f.name) for f in fields(self)})

    @property
    def renamed(self) -> bool:
        return self.orig is not None and self.symbol.strip() != self.orig_symbol


def _num_text(v: Any) -> str:
    if v is None:
        return ""
    if isinstance(v, float) and v.is_integer():
        return str(int(v)) if abs(v) < 1e15 else repr(v)
    return str(v)


def _form_values(table: Dict[str, Any], providers: Sequence[str]) -> Dict[str, str]:
    """Strings the form shows for one table; missing type / provider show the defaults."""
    return {
        "symbol": str(table.get("symbol", "")),
        "name": str(table.get("name", "")),
        "type": str(table.get("type", "stock")),
        "provider": str(table.get("provider") or (providers[0] if providers else "")),
        "provider_symbol": str(table.get("provider_symbol", "")),
        "currency": str(table.get("currency", "")),
        "holdings": _num_text(table.get("holdings")),
        "decimals": _num_text(table.get("decimals")),
    }


def _asset_tables(doc: Any) -> List[Any]:
    if "assets" not in doc:
        return []
    aot = doc["assets"]
    if not isinstance(aot, AoT):
        raise EditError("assets are not written as [[assets]] tables (inline array?); "
                        "the edit screen only handles [[assets]] tables")
    return list(aot)


def read_rows(text: str, providers: Sequence[str]) -> List[EditRow]:
    """``[[assets]]`` tables of the config text as form rows, in config order."""
    doc = tomlkit.parse(text)
    rows = []
    for i, t in enumerate(_asset_tables(doc)):
        vals = _form_values(t.unwrap(), providers)
        rows.append(EditRow(orig=i, orig_symbol=vals["symbol"], **vals))
    return rows


# ------------------------------------------------------------------- checks
def parse_holdings(text: str) -> Optional[float]:
    """'10', '0.25', '0,25' (decimal comma), '1_000'. Raises ValueError."""
    s = text.strip().replace("_", "")
    if "," in s and "." not in s and s.count(",") == 1:
        s = s.replace(",", ".")
    v = float(s)
    if not math.isfinite(v):
        raise ValueError(text)
    return v


def _holdings_value(text: str) -> Any:
    v = parse_holdings(text)
    assert v is not None
    return int(v) if v.is_integer() and abs(v) < 1e15 else v


def check_rows(rows: Sequence[EditRow], providers: Sequence[str]) -> List[str]:
    """Form checks before anything is written (D-047). Returns error messages."""
    errors: List[str] = []
    seen: Dict[Tuple[str, str], int] = {}
    for n, r in enumerate(rows, 1):
        sym = r.symbol.strip()
        who = sym or f"entry #{n}"
        if not sym:
            errors.append(f"entry #{n}: symbol is required")
        elif any(c.isspace() for c in sym):
            errors.append(f"{who}: symbol must not contain spaces")
        if r.type not in ASSET_TYPES:
            errors.append(f"{who}: type must be one of {', '.join(ASSET_TYPES)}")
        if r.provider not in providers:
            errors.append(f"{who}: unknown provider '{r.provider}'")
        if sym:
            key = (r.provider, sym)
            if key in seen:
                errors.append(f"{who}: configured twice for provider {r.provider}")
            seen[key] = n
        cur = r.currency.strip()
        if cur and not CURRENCY_RE.match(cur):
            errors.append(f"{who}: currency must be a 3-letter code, e.g. EUR")
        if r.type == "fx" and not cur:
            errors.append(f"{who}: an fx pair needs a currency (the quote currency, "
                          f"e.g. USD for EURUSD)")
        if r.holdings.strip():
            try:
                h = parse_holdings(r.holdings)
                if h is not None and h < 0:
                    errors.append(f"{who}: holdings must be a number >= 0")
            except ValueError:
                errors.append(f"{who}: holdings must be a number >= 0, e.g. 10 or 0.25")
        if r.decimals.strip():
            d = r.decimals.strip()
            if not d.isdigit() or not 0 <= int(d) <= 10:
                errors.append(f"{who}: decimals must be an integer 0..10")
    return errors


def csv_warnings(rows: Sequence[EditRow], provider_types: Dict[str, str],
                 provider_options: Dict[str, Dict[str, Any]]) -> List[str]:
    """Missing files of ``csv`` assets: a warning, not an error (the file may come later)."""
    out = []
    for r in rows:
        if provider_types.get(r.provider) != "csv":
            continue
        opts = provider_options.get(r.provider) or {}
        sym = r.symbol.strip()
        if not opts.get("dir"):
            out.append(f"{sym}: provider {r.provider} has no 'dir' option")
            continue
        p = csv_file_path(opts, sym, r.provider_symbol.strip() or sym)
        if not p.is_file():
            out.append(f"{sym}: CSV file not found: {p}")
    return out


# ------------------------------------------------------------------- render
def _split_trailing(body: str) -> Tuple[str, str]:
    """Split a table's text into its own lines and the trailing comment / blank lines."""
    lines = body.splitlines(keepends=True)
    k = len(lines)
    while k > 0 and (not lines[k - 1].strip() or lines[k - 1].lstrip().startswith("#")):
        k -= 1
    return "".join(lines[:k]), "".join(lines[k:])


def _apply(frag: Any, row: EditRow, old: Dict[str, str]) -> None:
    """Write the changed fields of ``row`` into the tomlkit fragment ``frag``."""
    for f in FIELDS:
        new = getattr(row, f).strip()
        if new == old.get(f, "").strip() and (new or f not in frag):
            continue
        if not new:
            if f in frag:
                del frag[f]
            continue
        if f == "holdings":
            frag[f] = _holdings_value(new)
        elif f == "decimals":
            frag[f] = int(new)
        else:
            frag[f] = new


def render(text: str, rows: Sequence[EditRow], providers: Sequence[str]) -> str:
    """New config text: ``rows`` (in this order) replace the ``[[assets]]`` tables.

    Everything outside the asset tables is kept as is. See the module docstring for how
    comments between the tables are handled. Call ``check_rows`` first.
    """
    doc = tomlkit.parse(text)
    tables = _asset_tables(doc)
    owns: List[str] = []
    gaps: List[str] = []
    for t in tables:
        own, gap = _split_trailing(t.as_string())
        owns.append(own)
        gaps.append(gap)
    n = len(tables)
    final_gap = gaps[-1] if n else ""
    nl = "\r\n" if "\r\n" in text else "\n"
    parts = []
    for k, row in enumerate(rows):
        if row.orig is not None and 0 <= row.orig < n:
            frag = tomlkit.parse(owns[row.orig])
            old = _form_values(tables[row.orig].unwrap(), providers)
        else:
            frag = tomlkit.document()
            old = {}
        _apply(frag, row, old)
        body = frag.as_string()
        if nl == "\r\n":                 # tomlkit writes new keys with "\n"
            body = body.replace("\r\n", "\n").replace("\n", "\r\n")
        if body and not body.endswith(("\n", "\r")):
            body += nl
        if k == len(rows) - 1:
            gap = final_gap              # the block after the last asset stays at the end
        elif k < n - 1:
            gap = gaps[k]                # comment / blank lines keep their list position
        else:
            gap = nl
        parts.append(f"[[assets]]{nl}{body}{gap}")
    if "assets" in doc:
        if not rows:
            del doc["assets"]
            out = doc.as_string()
            return out + final_gap if final_gap.strip() else out
        doc["assets"] = tomlkit.parse("".join(parts))["assets"]
        return doc.as_string()
    if not rows:
        return text
    sep = "" if text.endswith(("\n\n", "\r\n\r\n")) or not text else (nl if text.endswith("\n") else nl + nl)
    return text + sep + "".join(parts)


def validate(new_text: str, path: Optional[Path]) -> Optional[str]:
    """The same parsing the viewer and collector use; returns the error message or None."""
    try:
        parse_config(tomllib.loads(new_text), path)
    except tomllib.TOMLDecodeError as exc:   # pragma: no cover - render writes valid TOML
        return f"invalid TOML: {exc}"
    except ConfigError as exc:
        return str(exc)
    return None


# --------------------------------------------------------------------- save
def read_text(path: Path) -> str:
    """Config text with its line endings unchanged (``newline=""``)."""
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read()


def backup_path(path: Path) -> Path:
    return path.with_name(path.name + ".bak")


def save(path: Path, original: str, new_text: str) -> Path:
    """Write ``new_text`` to ``path`` if it still holds ``original`` (D-045).

    A symlinked config is written through the link. The previous file is kept as
    ``<name>.bak``; the new text goes to ``<name>.tmp`` first and replaces the file with
    ``os.replace`` (atomic on Linux and Windows). Returns the path written.
    """
    target = Path(os.path.realpath(path))
    if read_text(target) != original:
        raise ConflictError(f"{path} changed on disk since the edit screen opened it; "
                            f"nothing was saved. Close the editor and open it again.")
    tmp = target.with_name(target.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="") as fh:
        fh.write(new_text)
        fh.flush()
        os.fsync(fh.fileno())
    try:
        shutil.copymode(target, tmp)
    except OSError:                  # pragma: no cover - e.g. unusual file systems
        pass
    shutil.copy2(target, backup_path(target))
    os.replace(tmp, target)
    return target


@dataclass
class SaveResult:
    """What the viewer needs after a save: new / renamed symbols to offer a fetch for."""

    path: Path
    fetch_symbols: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


# ------------------------------------------------------------------ ui theme
def set_ui_theme(text: str, theme: str) -> str:
    """Config text with ``[ui] theme = "<theme>"`` (D-055). Everything else stays as is;
    an existing ``theme`` line keeps its comment, a missing ``[ui]`` table is added."""
    doc = tomlkit.parse(text)
    ui = doc.get("ui")
    if ui is None:
        ui = tomlkit.table()
        doc["ui"] = ui
    old = ui.get("theme")
    if isinstance(old, str) and str(old) == theme:
        return text
    item = tomlkit.string(theme)
    trivia = getattr(old, "trivia", None)
    if trivia is not None:
        item.trivia.indent = trivia.indent
        item.trivia.comment_ws = trivia.comment_ws
        item.trivia.comment = trivia.comment
    ui["theme"] = item
    out = doc.as_string()
    if "\r\n" in text:
        out = out.replace("\r\n", "\n").replace("\n", "\r\n")
    return out


def save_ui_theme(path: Path, theme: str) -> bool:
    """Write the theme picked in the palette to config.toml through ``save`` (``.bak``,
    atomic replace). Returns False when nothing had to change."""
    text = read_text(path)
    new_text = set_ui_theme(text, theme)
    if new_text == text:
        return False
    err = validate(new_text, path)
    if err:
        raise EditError(err)
    save(path, text, new_text)
    return True
