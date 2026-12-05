"""Textual two-pane viewer. Reads the SQLite cache only; never calls providers (D-003).

Layout:  [ asset list + setup ] [ detail: table | chart ]   (detail_pane = "right")
CSS is inline (not a .tcss file) so the app also runs from a .pyz (D-007).
One shared time scope drives the list, the table and the chart (D-014).
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.widgets import (ContentSwitcher, DataTable, Footer, Header, Input, Label, ListItem,
                             ListView, Static)
from textual_plotext import PlotextPlot

from .. import __version__
from ..analytics import (SCOPE_KEYS, Stats, chart_series, compute_stats, fmt_age, fmt_num,
                         fmt_pct, fmt_ts, fmt_volume)
from ..cache import Cache
from ..config import Config
from ..models import DAILY, Asset

CSS = """
#main { height: 1fr; }
#left { width: 40; min-width: 24; border: round $primary-darken-2; }
#left:focus-within { border: round $accent; }
#left-title, #setup-title { text-style: bold; color: $accent; padding: 0 1; }
#filter { display: none; height: 3; margin: 0 1; }
#filter.visible { display: block; }
#assets { height: 1fr; min-height: 5; background: transparent; }
#assets > ListItem { padding: 0 1; }
#setup-box { height: auto; max-height: 40%; }
#setup { padding: 0 1; color: $text-muted; }
#detail { width: 1fr; border: round $primary-darken-2; }
#detail-title { padding: 0 1; height: auto; text-style: bold; }
#switcher { height: 1fr; }
#table-view { height: 1fr; }
#overview { height: auto; max-height: 60%; }
#scopes-title { padding: 1 1 0 1; text-style: bold; color: $accent; }
#scopes { height: auto; }
#chart { height: 1fr; }
#status { height: 1; padding: 0 1; background: $panel; color: $text-muted; }
"""


def _color_pct(v: Optional[float]) -> str:
    if v is None:
        return "-"
    c = "green" if v > 0 else "red" if v < 0 else "white"
    return f"[{c}]{fmt_pct(v)}[/]"


class AssetList(ListView):
    """ListView whose PageUp/PageDown/Home/End move the selection, not just the scroll."""

    BINDINGS = [
        Binding("pageup", "page(-1)", "Page up", show=False),
        Binding("pagedown", "page(1)", "Page down", show=False),
        Binding("home", "jump(0)", "First", show=False),
        Binding("end", "jump(-1)", "Last", show=False),
    ]

    def action_page(self, direction: int) -> None:
        n = len(self)
        if not n:
            return
        step = max(1, self.scrollable_content_region.height - 1)
        cur = self.index or 0
        self.index = max(0, min(n - 1, cur + direction * step))

    def action_jump(self, where: int) -> None:
        n = len(self)
        if n:
            self.index = 0 if where == 0 else n - 1


class AssetVwrApp(App):
    TITLE = "asset_vwr"
    CSS = CSS
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("tab", "toggle_view", "Table/Chart", priority=True),
        Binding("v", "toggle_view", "Table/Chart", show=False),
        Binding("plus,equals_sign", "scope(1)", "+Scope"),
        Binding("minus", "scope(-1)", "-Scope"),
        Binding("r", "reload", "Refresh"),
        Binding("t", "toggle_realtime", "Real-time"),
        Binding("slash", "filter", "Filter"),
        Binding("escape", "clear_filter", "Clear filter", show=False),
        Binding("j", "cursor(1)", "Down", show=False),
        Binding("k", "cursor(-1)", "Up", show=False),
    ]

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.cache: Optional[Cache] = None
        self.view = cfg.ui.default_view
        self.scope = cfg.ui.default_scope if cfg.ui.default_scope in SCOPE_KEYS else "1D"
        self.realtime = False
        self.selected = 0                       # index into cfg.assets
        self.filter_text = ""
        self.shown: List[int] = list(range(len(cfg.assets)))   # cfg.assets indices shown
        self.stats: Dict[int, Stats] = {}
        self.labels: Dict[int, Label] = {}
        self.last_reload = 0.0

    # --------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Header()
        left = Vertical(
            Label("", id="left-title"),
            Input(placeholder="filter symbol / name", id="filter"),
            AssetList(*self._list_items(), id="assets"),
            Label("Setup", id="setup-title"),
            VerticalScroll(Static("", id="setup"), id="setup-box"),
            id="left",
        )
        detail = Vertical(
            Static("", id="detail-title"),
            ContentSwitcher(
                Vertical(
                    DataTable(id="overview", cursor_type="row", zebra_stripes=True),
                    Label("", id="scopes-title"),
                    DataTable(id="scopes", cursor_type="none", zebra_stripes=True),
                    id="table-view",
                ),
                PlotextPlot(id="chart"),
                initial="table-view" if self.view == "table" else "chart",
                id="switcher",
            ),
            id="detail",
        )
        panes = [left, detail] if self.cfg.ui.detail_pane == "right" else [detail, left]
        yield Horizontal(*panes, id="main")
        yield Static("", id="status")
        yield Footer()

    def _list_items(self) -> List[ListItem]:
        self.labels = {}
        items = []
        for i in self.shown:
            lbl = Label(self.cfg.assets[i].symbol)
            self.labels[i] = lbl
            items.append(ListItem(lbl))
        return items

    def on_mount(self) -> None:
        self.sub_title = f"v{__version__}"
        ov = self.query_one("#overview", DataTable)
        ov.can_focus = False
        ov.add_columns("Symbol", "Name", "Ccy", "Price", "Chg %", "High", "Low", "Volume", "Upd")
        sc = self.query_one("#scopes", DataTable)
        sc.can_focus = False
        sc.add_columns("Scope", "Ref", "Change", "Chg %", "High", "Low", "Volume")
        self.query_one("#setup-box", VerticalScroll).can_focus = False
        self.rt_timer = self.set_interval(self.cfg.ui.realtime_interval, self.action_reload, pause=True)
        self.query_one("#assets", AssetList).focus()
        self.action_reload()

    # ----------------------------------------------------------------- data
    def _open_cache(self) -> None:
        if self.cache is None:
            self.cache = Cache.open_ro(self.cfg.cache_path)

    @property
    def asset(self) -> Optional[Asset]:
        a = self.cfg.assets
        if self.selected not in self.shown:
            return None
        return a[self.selected] if 0 <= self.selected < len(a) else None

    def action_reload(self) -> None:
        """Re-read the cache (manual 'r' or real-time timer). Never fetches from providers."""
        self._open_cache()
        self.last_reload = time.time()
        self.stats = {}
        if self.cache:
            for i, a in enumerate(self.cfg.assets):
                try:
                    self.stats[i] = compute_stats(self.cache, a, self.cfg.providers.get(a.provider),
                                                  self.scope)
                except Exception as exc:  # corrupt/locked db should not kill the UI
                    self.notify(f"{a.symbol}: {exc}", severity="error")
        self._render_list()
        self._render_setup()
        self._render_detail()

    # --------------------------------------------------------------- render
    def _render_list(self) -> None:
        f = f"  [dim]/{self.filter_text}[/]" if self.filter_text else ""
        n = f" {len(self.shown)}/{len(self.cfg.assets)}" if self.filter_text else ""
        self.query_one("#left-title", Label).update(f"Assets · {self.scope}{n}{f}")
        for i, lbl in self.labels.items():
            st = self.stats.get(i)
            chg = _color_pct(st.change_pct) if st else "-"
            lbl.update(f"{self.cfg.assets[i].symbol:<11.11} {chg}")

    def _render_setup(self) -> None:
        lines = []
        for p in self.cfg.providers.values():
            n = len(self.cfg.assets_for(p.name))
            state = "on" if p.enabled else "[dim]off[/]"
            lines.append(f"[b]{p.name}[/] ({p.type}) {state}, {n} assets")
            lines.append(f"  intervals: {', '.join(p.intervals)}")
            if self.cache:
                s = self.cache.provider_status(p.name)
                if s.last_run:
                    err = f", [red]{s.errors} err[/]" if s.errors else ""
                    lines.append(f"  last run: {fmt_age(s.last_run)} ago, {s.ok} ok{err}")
                    if s.last_error:
                        lines.append(f"  [red]{s.last_error[:60]}[/]")
                else:
                    lines.append("  last run: never")
        types: Dict[str, int] = {}
        for a in self.cfg.assets:
            types[a.type] = types.get(a.type, 0) + 1
        lines.append("types: " + ", ".join(f"{k} {v}" for k, v in sorted(types.items())))
        self.query_one("#setup", Static).update("\n".join(lines))

    def _render_detail(self) -> None:
        a = self.asset
        st = self.stats.get(self.selected)
        title = self.query_one("#detail-title", Static)
        if not self.cache:
            title.update("[red]No cache yet.[/] Run [b]asset_vwr-collect[/] first "
                         f"(expected at {self.cfg.cache_path}).")
        elif a is None:
            title.update("No matching assets." if self.cfg.assets else
                         "No assets configured. Add [[assets]] entries to the config.")
        else:
            name = (st.name if st else "") or a.name
            ccy = (st.currency if st else "") or a.currency
            price = fmt_num(st.price) if st else "-"
            chg = _color_pct(st.change_pct) if st else "-"
            title.update(f"{a.symbol}  {name}  [dim]{a.type} {ccy}[/]   {price}  {chg} ({self.scope})")
        self._render_status()
        if self.view == "table":
            self._render_table()
        else:
            self._render_chart()

    def _render_status(self) -> None:
        rt = f"[green]RT {self.cfg.ui.realtime_interval:g}s[/]" if self.realtime else "RT off"
        st = self.stats.get(self.selected)
        age = fmt_age(st.updated) if st and st.updated else "-"
        self.query_one("#status", Static).update(
            f"view {self.view} | scope {self.scope} | {rt} | data age {age} | "
            f"read {time.strftime('%H:%M:%S', time.localtime(self.last_reload))}"
        )

    def _render_table(self) -> None:
        ov = self.query_one("#overview", DataTable)
        ov.clear()
        for i in self.shown:
            a = self.cfg.assets[i]
            st = self.stats.get(i) or Stats()
            ov.add_row(a.symbol, ((st.name or a.name) or "")[:24], st.currency or a.currency,
                       fmt_num(st.price), _color_pct(st.change_pct), fmt_num(st.high),
                       fmt_num(st.low), fmt_volume(st.volume), fmt_age(st.updated))
        if self.selected in self.shown:
            ov.move_cursor(row=self.shown.index(self.selected))
        sc = self.query_one("#scopes", DataTable)
        sc.clear()
        a = self.asset
        self.query_one("#scopes-title", Label).update(f"Scopes: {a.symbol}" if a else "")
        if not (a and self.cache):
            return
        pcfg = self.cfg.providers.get(a.provider)
        for scope in SCOPE_KEYS:
            s = compute_stats(self.cache, a, pcfg, scope)
            marker = "> " if scope == self.scope else "  "
            sc.add_row(marker + scope, fmt_num(s.ref), fmt_num(s.change), _color_pct(s.change_pct),
                       fmt_num(s.high), fmt_num(s.low), fmt_volume(s.volume))

    def _render_chart(self) -> None:
        widget = self.query_one("#chart", PlotextPlot)
        plt = widget.plt
        plt.clear_data()
        a = self.asset
        bars, iv = ([], DAILY)
        if a and self.cache:
            bars, iv = chart_series(self.cache, a, self.cfg.providers.get(a.provider), self.scope)
        if not bars:
            plt.title(f"{a.symbol if a else ''} {self.scope}: no cached data")
            widget.refresh()
            return
        closes = [b.close for b in bars]
        xs = list(range(len(bars)))
        st = self.stats.get(self.selected)
        if st and st.change_pct is not None:
            pct = st.change_pct              # same number as list and table
        else:
            pct = (closes[-1] / closes[0] - 1) * 100 if closes[0] else 0.0
        plt.plot(xs, closes, marker="braille", color="green" if pct >= 0 else "red")
        n = min(6, len(bars))
        pos = [round(i * (len(bars) - 1) / max(n - 1, 1)) for i in range(n)]
        plt.xticks(pos, [fmt_ts(bars[p].ts, iv) for p in pos])
        plt.title(f"{a.symbol}  {self.scope}  ({iv} bars, {len(bars)} pts)  {pct:+.2f}%")
        widget.refresh()

    # --------------------------------------------------------------- filter
    async def _apply_filter(self, text: str) -> None:
        self.filter_text = text.strip()
        needle = self.filter_text.lower()
        self.shown = [
            i for i, a in enumerate(self.cfg.assets)
            if not needle or needle in a.symbol.lower() or needle in a.name.lower()
            or needle in ((self.stats.get(i) or Stats()).name or "").lower()
        ]
        lv = self.query_one("#assets", AssetList)
        await lv.clear()
        await lv.extend(self._list_items())
        if self.shown:
            if self.selected not in self.shown:
                self.selected = self.shown[0]
            lv.index = self.shown.index(self.selected)
        self._render_list()
        self._render_detail()

    @on(Input.Changed, "#filter")
    async def _filter_changed(self, event: Input.Changed) -> None:
        await self._apply_filter(event.value)

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self) -> None:
        self.query_one("#assets", AssetList).focus()

    def action_filter(self) -> None:
        inp = self.query_one("#filter", Input)
        inp.add_class("visible")
        inp.focus()

    async def action_clear_filter(self) -> None:
        inp = self.query_one("#filter", Input)
        if not inp.has_class("visible") and not self.filter_text:
            return
        inp.value = ""
        inp.remove_class("visible")
        await self._apply_filter("")
        self.query_one("#assets", AssetList).focus()

    # -------------------------------------------------------------- actions
    def on_list_view_highlighted(self, event: ListView.Highlighted) -> None:
        idx = event.list_view.index
        if idx is None or not (0 <= idx < len(self.shown)):
            return
        if self.shown[idx] != self.selected:
            self.selected = self.shown[idx]
            self._render_detail()

    def action_cursor(self, step: int) -> None:
        lv = self.query_one("#assets", AssetList)
        lv.action_cursor_down() if step > 0 else lv.action_cursor_up()

    def check_action(self, action: str, parameters: tuple) -> Optional[bool]:
        # Tab is a priority binding; don't toggle the view while typing a filter.
        if action == "toggle_view" and isinstance(self.focused, Input):
            return False
        return True

    def action_toggle_view(self) -> None:
        self.view = "chart" if self.view == "table" else "table"
        self.query_one("#switcher", ContentSwitcher).current = (
            "chart" if self.view == "chart" else "table-view")
        self._render_detail()

    def action_scope(self, step: int) -> None:
        """'+' widens, '-' narrows the shared scope (list, table and chart)."""
        i = SCOPE_KEYS.index(self.scope)
        new = SCOPE_KEYS[max(0, min(len(SCOPE_KEYS) - 1, i + step))]
        if new != self.scope:
            self.scope = new
            self.action_reload()

    def action_toggle_realtime(self) -> None:
        self.realtime = not self.realtime
        if self.realtime:
            self.rt_timer.resume()
            self.action_reload()
        else:
            self.rt_timer.pause()
        self._render_status()
