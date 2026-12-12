"""Edit screen ``e``: add, delete, modify and reorder assets in config.toml (D-044).

Left: the assets in config order. Right: a form for the highlighted asset; typing
changes the working copy at once, nothing is written before ``Ctrl+S``. The file logic
(keep comments, checks, ``.bak``, refuse when the file changed on disk) lives in
``config_edit.py`` (D-045, D-047). Holdings are shown as plain numbers even in privacy
mode (D-049). Deleting an asset keeps its cached data; a renamed asset starts without
history (D-048).

A ModalScreen, so the viewer's keys (``q``, ``s``, ``+`` …) are inactive here.
"""
from __future__ import annotations

from pathlib import Path
from typing import List, Optional, Sequence

from textual import on
from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Input, Label, ListItem, ListView, Select, Static

try:                                   # Textual >= 2 has its own content markup
    from textual.markup import escape
except ImportError:                    # pragma: no cover - Textual 1.x renders Rich markup
    from rich.markup import escape

from .. import config_edit as ce
from ..config import Config
from ..models import ASSET_TYPES
from .dialogs import ConfirmScreen

PLACEHOLDERS = {
    "symbol": "required, e.g. EBS.VI",
    "name": "optional display name",
    "provider_symbol": "optional, e.g. BTC-EUR or EURUSD=X",
    "currency": "optional, 3 letters, e.g. USD (fx: required)",
    "holdings": "optional, units held, e.g. 10 or 0.25",
    "decimals": "optional, price decimals 0..10",
}
HINT = ("a add · d delete · Enter edit · Shift+↑/↓ move · Ctrl+S save · "
        "Esc back to the list / cancel")


class EditScreen(ModalScreen):
    """Dismisses with a ``config_edit.SaveResult`` after a save, or None."""

    DEFAULT_CSS = """
    EditScreen { align: center middle; }
    #edit-box { width: 100%; height: 100%; border: round $accent; background: $surface;
                padding: 0 1; }
    #edit-title { text-style: bold; color: $accent; }
    #edit-main { height: 1fr; }
    #edit-left { width: 44; border: round $primary-darken-2; }
    #edit-left:focus-within { border: round $accent; }
    #edit-list-header { padding: 0 1; color: $text-muted; text-style: bold; }
    #edit-list { height: 1fr; background: transparent; }
    #edit-list > ListItem { padding: 0 1; }
    #edit-form { width: 1fr; border: round $primary-darken-2; padding: 0 1; }
    #edit-form:focus-within { border: round $accent; }
    .edit-label { color: $text-muted; margin-top: 1; }
    #edit-form Input, #edit-form Select { width: 100%; }
    #edit-msg { height: auto; max-height: 8; padding: 0 1; }
    #edit-hint { color: $text-muted; }
    """
    BINDINGS = [
        Binding("a", "add", "Add"),
        Binding("d", "delete", "Delete"),
        Binding("shift+up", "move(-1)", "Move up"),
        Binding("shift+down", "move(1)", "Move down"),
        Binding("ctrl+s", "save", "Save"),
        Binding("escape", "back", "Back / cancel"),
    ]

    def __init__(self, cfg: Config, path: Path, text: str, rows: List[ce.EditRow]):
        super().__init__()
        self.cfg = cfg
        self.path = path
        self.orig_text = text                  # file content when opened (D-045)
        self.providers: List[str] = list(cfg.providers)
        self.rows = rows
        self._initial = self._snapshot()
        self.cur: Optional[int] = 0 if rows else None

    # ----------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        with Vertical(id="edit-box"):
            yield Label(f"Edit assets · {escape(str(self.path))}", id="edit-title")
            with Horizontal(id="edit-main"):
                with Vertical(id="edit-left"):
                    yield Label(self._header(), id="edit-list-header")
                    yield ListView(*self._items(), id="edit-list")
                with VerticalScroll(id="edit-form"):
                    for f in ce.FIELDS:
                        yield Label(ce.LABELS[f], classes="edit-label")
                        if f == "type":
                            yield Select([(t, t) for t in ASSET_TYPES], allow_blank=False,
                                         value="stock", id="f-type")
                        elif f == "provider":
                            yield Select([(p, p) for p in self.providers], allow_blank=False,
                                         value=self.providers[0], id="f-provider")
                        else:
                            yield Input(placeholder=PLACEHOLDERS.get(f, ""), id=f"f-{f}")
            yield Static("", id="edit-msg")
            yield Label(HINT, id="edit-hint")

    @staticmethod
    def _header() -> str:
        return f"{'Symbol':<16} {'Type':<6} Provider"

    def _row_text(self, r: ce.EditRow) -> str:
        mark = "+" if r.orig is None else ("*" if self._changed(r) else " ")
        sym = r.symbol.strip() or "(new)"
        return escape(f"{mark}{sym:<15.15} {r.type:<6} {r.provider}")

    def _items(self) -> List[ListItem]:
        return [ListItem(Label(self._row_text(r))) for r in self.rows]

    def on_mount(self) -> None:
        self._fill_form()
        lv = self.query_one("#edit-list", ListView)
        if self.rows:
            lv.index = 0
        lv.focus()

    # ------------------------------------------------------------------ state
    def _snapshot(self):
        return [(r.orig, tuple(v.strip() for v in r.values().values())) for r in self.rows]

    @property
    def dirty(self) -> bool:
        return self._snapshot() != self._initial

    def _changed(self, r: ce.EditRow) -> bool:
        if r.orig is None:
            return True
        for orig, vals in self._initial:
            if orig == r.orig:
                return vals != tuple(v.strip() for v in r.values().values())
        return True

    def _fill_form(self) -> None:
        """Show the current row in the form (or an empty, disabled form)."""
        r = self.rows[self.cur] if self.cur is not None else None
        for f in ce.FIELDS:
            w = self.query_one(f"#f-{f}")
            w.disabled = r is None
            if r is None:
                continue
            val = getattr(r, f)
            if isinstance(w, Select):
                if f == "provider" and val not in self.providers:
                    val = self.providers[0]
                if w.value != val:
                    w.value = val
            elif isinstance(w, Input) and w.value != val:
                w.value = val

    def _relabel(self, i: int) -> None:
        lv = self.query_one("#edit-list", ListView)
        if 0 <= i < len(lv):
            lv.children[i].query_one(Label).update(self._row_text(self.rows[i]))

    async def _rebuild(self, index: Optional[int]) -> None:
        lv = self.query_one("#edit-list", ListView)
        await lv.clear()
        await lv.extend(self._items())
        self.cur = index if self.rows else None
        if self.cur is not None:
            lv.index = self.cur
        self._fill_form()

    def _msg(self, text: str = "", style: str = "") -> None:
        self.query_one("#edit-msg", Static).update(f"[{style}]{text}[/]" if style and text
                                                   else text)

    # ----------------------------------------------------------------- events
    @on(ListView.Highlighted, "#edit-list")
    def _highlighted(self, event: ListView.Highlighted) -> None:
        idx = event.list_view.index
        if idx is not None and 0 <= idx < len(self.rows) and idx != self.cur:
            self.cur = idx
            self._fill_form()

    @on(ListView.Selected, "#edit-list")
    def _selected(self) -> None:
        """Enter in the list: edit the asset in the form."""
        if self.cur is not None:
            self.query_one("#f-symbol", Input).focus()

    @on(Input.Changed)
    def _input_changed(self, event: Input.Changed) -> None:
        f = (event.input.id or "")[2:]
        if self.cur is None or f not in ce.FIELDS:
            return
        r = self.rows[self.cur]
        if getattr(r, f) != event.value:
            setattr(r, f, event.value)
            self._relabel(self.cur)
            self._msg()

    @on(Select.Changed)
    def _select_changed(self, event: Select.Changed) -> None:
        f = (event.select.id or "")[2:]
        if self.cur is None or f not in ("type", "provider") or not isinstance(event.value, str):
            return
        r = self.rows[self.cur]
        if getattr(r, f) != event.value:
            setattr(r, f, event.value)
            self._relabel(self.cur)
            self._msg()

    # ---------------------------------------------------------------- actions
    def _list_focused(self) -> bool:
        return self.focused is self.query_one("#edit-list", ListView)

    async def action_add(self) -> None:
        """New asset after the highlighted one; the form gets the focus."""
        if not self._list_focused():
            return
        at = 0 if self.cur is None else self.cur + 1
        self.rows.insert(at, ce.EditRow(provider=self.providers[0]))
        await self._rebuild(at)
        self.query_one("#f-symbol", Input).focus()
        self._msg("New asset: fill in the symbol (and what else applies), then Ctrl+S.")

    def action_delete(self) -> None:
        if not self._list_focused() or self.cur is None:
            return
        r = self.rows[self.cur]
        sym = r.symbol.strip() or "(new)"
        if r.orig is None:
            text = f"Remove the new asset {escape(sym)}?"
        else:
            text = (f"Delete [b]{escape(sym)}[/] from the config?\n\n"
                    "Its cached data stays in the cache (nothing is deleted there).\n"
                    "The file changes only when you save with Ctrl+S.")

        async def done(yes: Optional[bool]) -> None:
            if yes and self.cur is not None:
                del self.rows[self.cur]
                await self._rebuild(min(self.cur, len(self.rows) - 1) if self.rows else None)
                self._msg(f"{sym} removed (not saved yet).")

        self.app.push_screen(ConfirmScreen(text, "Delete asset"), done)

    async def action_move(self, step: int) -> None:
        """Shift+↑ / Shift+↓: move the asset; config order is the list's 'config' sort."""
        if self.cur is None:
            return
        j = self.cur + step
        if not 0 <= j < len(self.rows):
            return
        self.rows[self.cur], self.rows[j] = self.rows[j], self.rows[self.cur]
        focused = self.focused
        await self._rebuild(j)
        if focused is not None and focused.is_attached:
            focused.focus()

    def action_back(self) -> None:
        """Esc: from the form back to the list; in the list close (ask if unsaved)."""
        if not self._list_focused():
            self.query_one("#edit-list", ListView).focus()
            return
        if not self.dirty:
            self.dismiss(None)
            return

        def done(yes: Optional[bool]) -> None:
            if yes:
                self.dismiss(None)

        self.app.push_screen(ConfirmScreen("Discard the unsaved changes?", "Unsaved changes"),
                             done)

    def action_save(self) -> None:
        """Ctrl+S: check, ask about renames, write config.toml, close (D-045 … D-048)."""
        if not self.dirty:
            self.app.notify("No changes to save.", timeout=3)
            self.dismiss(None)
            return
        errors = ce.check_rows(self.rows, self.providers)
        if errors:
            self._show_errors(errors)
            return
        try:
            new_text = ce.render(self.orig_text, self.rows, self.providers)
        except ce.EditError as exc:
            self._show_errors([str(exc)])
            return
        err = ce.validate(new_text, self.path)
        if err:
            self._show_errors([err])
            return
        renamed = [r for r in self.rows if r.renamed]
        if not renamed:
            self._write(new_text)
            return
        lines = "\n".join(f"  {escape(r.orig_symbol)} → {escape(r.symbol.strip())}"
                          for r in renamed)
        text = (f"Renamed:\n{lines}\n\nThe cached history stays under the old symbol; the "
                "new symbol starts without history (nothing is moved). Save anyway?")

        def done(yes: Optional[bool]) -> None:
            if yes:
                self._write(new_text)

        self.app.push_screen(ConfirmScreen(text, "Rename"), done)

    def _show_errors(self, errors: Sequence[str]) -> None:
        shown = list(errors[:6])
        if len(errors) > 6:
            shown.append(f"… and {len(errors) - 6} more")
        self._msg("Not saved:\n" + "\n".join(escape(e) for e in shown), "red")

    def _write(self, new_text: str) -> None:
        try:
            written = ce.save(self.path, self.orig_text, new_text)
        except (ce.EditError, OSError) as exc:
            self._show_errors([str(exc)])
            return
        types = {p.name: p.type for p in self.cfg.providers.values()}
        opts = {p.name: p.options for p in self.cfg.providers.values()}
        fetch = [r.symbol.strip() for r in self.rows if r.orig is None or r.renamed]
        changed = [r for r in self.rows if self._changed(r)]
        self.dismiss(ce.SaveResult(path=written, fetch_symbols=fetch,
                                   warnings=ce.csv_warnings(changed, types, opts)))
