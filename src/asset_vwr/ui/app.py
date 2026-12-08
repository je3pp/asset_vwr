"""Textual two-pane viewer. Reads the SQLite cache only; never calls providers (D-003).

Layout:  [ top bar: status ............................ asset_vwr vX.Y.Z ]   (D-018)
         [ asset list ] [ detail: table | chart ]                          (detail_pane = "right")
         [ footer: key hints ]
CSS is inline (not a .tcss file) so the app also runs from a .pyz (D-007).
One shared time scope drives the list, the table and the chart (D-014).
Setup / info lives in a pop-up screen opened with 'i' (D-016).
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional

from textual import on
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widget import Widget
from textual.widgets import (ContentSwitcher, DataTable, Footer, Input, Label, ListItem,
                             ListView, Static)
from textual_plotext import PlotextPlot

try:                                   # Textual >= 2 has its own content markup
    from textual.markup import escape
except ImportError:                    # pragma: no cover - Textual 1.x renders Rich markup
    from rich.markup import escape

from .. import __author__, __copyright_year__, __email__, __license__, __version__
from .. import news
from ..analytics import (SCOPE_KEYS, SORT_LABELS, SORT_MODES, Stats, chart_series,
                         compute_stats, fmt_age, fmt_num, fmt_pct, fmt_ts, fmt_volume,
                         has_volume, price_digits, sort_indices)
from ..cache import Cache
from ..config import Config
from ..models import DAILY, Asset

CSS = """
#topbar { dock: top; height: 1; background: $panel; }
#status { width: 1fr; height: 1; padding: 0 1; color: $text-muted; }
#brand { width: auto; height: 1; padding: 0 1; color: $accent; text-style: bold; }
#main { height: 1fr; }
#left { width: 40; min-width: 24; border: round $primary-darken-2; }
#left:focus-within { border: round $accent; }
#left-title { text-style: bold; color: $accent; padding: 0 1; }
#filter { display: none; height: 3; margin: 0 1; }
#filter.visible { display: block; }
#assets { height: 1fr; min-height: 5; background: transparent; }
#assets > ListItem { padding: 0 1; }
#detail { width: 1fr; border: round $primary-darken-2; }
#detail:focus, #detail:focus-within { border: round $accent; }
#detail-title { padding: 0 1; height: auto; text-style: bold; }
#switcher { height: 1fr; }
#table-view { height: 1fr; }
#overview { height: auto; max-height: 60%; }
#scopes-title { padding: 1 1 0 1; text-style: bold; color: $accent; }
#scopes { height: auto; }
#chart { height: 1fr; }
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


class DetailPane(Vertical):
    """The right (or left) detail pane. Focusable as a whole, so the command palette's
    "Maximize" maximizes table or chart (D-019). It has no keys of its own; navigation
    keys fall through to the app, which moves the asset selection."""

    can_focus = True


class InfoScreen(ModalScreen):
    """Setup / info pop-up ('i'). Shows a snapshot taken when it was opened (D-016)."""

    DEFAULT_CSS = """
    InfoScreen { align: center middle; }
    #info-box { width: 80%; max-width: 100; height: auto; max-height: 90%;
                border: round $accent; background: $surface; padding: 0 1; }
    #info-title { text-style: bold; color: $accent; }
    #info-scroll { height: auto; max-height: 70vh; }
    #info { padding: 0 0 1 0; }
    #info-hint { color: $text-muted; }
    """
    BINDINGS = [Binding("i,escape,q", "close", "Close")]
    TITLE = "Setup / Info"
    HINT = "i / Esc / q: close"

    def __init__(self, text: str):
        super().__init__()
        self.text = text

    def compose(self) -> ComposeResult:
        with Vertical(id="info-box"):
            yield Label(self.TITLE, id="info-title")
            yield VerticalScroll(Static(self.text, id="info"), id="info-scroll")
            yield Label(self.HINT, id="info-hint")

    def on_mount(self) -> None:
        self.query_one("#info-scroll", VerticalScroll).focus()

    def action_close(self) -> None:
        self.dismiss()


class NoBrowserScreen(InfoScreen):
    """Shown by 'n' when no browser can be opened (no desktop session, D-024).
    The URL is plain, selectable text for copy & paste."""

    BINDINGS = [Binding("escape,enter,q,n", "close", "Close")]
    TITLE = "No browser configured"
    HINT = "Esc / Enter / q: close"

    def __init__(self, url: str, copied: bool = True):
        self.url = url
        note = " (also copied to the clipboard, if your terminal supports it)" if copied else ""
        text = (f"Search URL{note}:\n\n{escape(url)}\n\n"
                "[dim]Select the URL with the mouse (Shift+drag in most terminals) to copy it.\n"
                "To open a browser instead: run in a desktop session, or set $BROWSER\n"
                "(WSL: works without $BROWSER). See README, 'News'.[/]")
        super().__init__(text)


class AssetVwrApp(App):
    TITLE = "asset_vwr"
    CSS = CSS
    # No priority bindings: Tab / Shift+Tab are Textual's focus keys (left <-> right pane),
    # and keys typed into the filter Input reach the Input first (D-019).
    BINDINGS = [
        Binding("q", "quit", "Quit"),
        Binding("space", "toggle_view", "Table/Chart"),
        Binding("plus,equals_sign", "scope(1)", "+Scope"),
        Binding("minus", "scope(-1)", "-Scope"),
        Binding("s", "sort", "Sort"),
        Binding("n", "news", "News"),
        Binding("r", "reload", "Refresh"),
        Binding("t", "toggle_realtime", "Real-time"),
        Binding("slash", "filter", "Filter"),
        Binding("i", "info", "Info"),            # last: least important (D-029)
        Binding("escape", "clear_filter", "Clear filter", show=False),
        # Navigation works whichever pane has focus; AssetList's own bindings win when it has it.
        Binding("j,down", "cursor(1)", "Down", show=False),
        Binding("k,up", "cursor(-1)", "Up", show=False),
        Binding("pagedown", "page(1)", "Page down", show=False),
        Binding("pageup", "page(-1)", "Page up", show=False),
        Binding("home", "jump(0)", "First", show=False),
        Binding("end", "jump(-1)", "Last", show=False),
    ]

    def __init__(self, cfg: Config):
        super().__init__()
        self.cfg = cfg
        self.cache: Optional[Cache] = None
        self.view = cfg.ui.default_view
        self.scope = cfg.ui.default_scope if cfg.ui.default_scope in SCOPE_KEYS else "1D"
        self.sort_mode = cfg.ui.default_sort if cfg.ui.default_sort in SORT_MODES else "config"
        self.realtime = False
        self.selected = 0                       # index into cfg.assets
        self.filter_text = ""
        self.shown: List[int] = list(range(len(cfg.assets)))   # cfg.assets indices, list order
        self.stats: Dict[int, Stats] = {}
        self.labels: List[Label] = []           # list row position -> label
        self.last_reload = 0.0
        self._focus_back: Optional[Widget] = None   # pane to refocus after the filter

    # --------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Horizontal(Static("", id="status"), Static("", id="brand"), id="topbar")
        left = Vertical(
            Label("", id="left-title"),
            Input(placeholder="filter symbol / name", id="filter"),
            AssetList(*self._list_items(), id="assets"),
            id="left",
        )
        detail = DetailPane(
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
        yield Footer()

    def _list_items(self) -> List[ListItem]:
        self.labels = []
        items = []
        for i in self.shown:
            lbl = Label(self.cfg.assets[i].symbol)
            self.labels.append(lbl)
            items.append(ListItem(lbl))
        return items

    async def on_mount(self) -> None:
        self.sub_title = f"v{__version__}"
        self.query_one("#brand", Static).update(f"asset_vwr v{__version__}")
        ov = self.query_one("#overview", DataTable)
        ov.can_focus = False
        ov.add_columns("Symbol", "Name", "Ccy", "Price", "Chg %", "High", "Low", "Volume", "Upd")
        sc = self.query_one("#scopes", DataTable)
        sc.can_focus = False
        sc.add_columns("Scope", "Ref", "Change", "Chg %", "High", "Low", "Volume")
        self.rt_timer = self.set_interval(self.cfg.ui.realtime_interval, self.action_reload, pause=True)
        self.query_one("#detail", DetailPane).focus()      # start focus: detail pane (D-019)
        await self.action_reload()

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

    async def action_reload(self) -> None:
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
        await self._sync_list()       # best/worst order may change with new data
        self._render_detail()

    # ---------------------------------------------------------- list order
    def _compute_shown(self) -> List[int]:
        """Filtered (D-015) and sorted (D-017) cfg.assets indices, in list order."""
        needle = self.filter_text.lower()
        idx = [
            i for i, a in enumerate(self.cfg.assets)
            if not needle or needle in a.symbol.lower() or needle in a.name.lower()
            or needle in ((self.stats.get(i) or Stats()).name or "").lower()
        ]
        return sort_indices(self.cfg.assets, self.stats, idx, self.sort_mode)

    async def _sync_list(self) -> None:
        """Bring the ListView in line with filter + sort. The selection follows the asset."""
        new = self._compute_shown()
        lv = self.query_one("#assets", AssetList)
        if len(new) != len(self.shown) or len(lv) != len(new):
            self.shown = new
            await lv.clear()
            await lv.extend(self._list_items())
        else:
            self.shown = new          # same length: rows are relabelled in place, no flicker
        if self.shown:
            if self.selected not in self.shown:
                self.selected = self.shown[0]
            pos = self.shown.index(self.selected)
            if lv.index != pos:
                lv.index = pos
        self._render_list()

    # --------------------------------------------------------------- render
    def _render_list(self) -> None:
        sort = SORT_LABELS.get(self.sort_mode, "")
        s = f" · {sort}" if sort else ""
        f = f"  [dim]/{self.filter_text}[/]" if self.filter_text else ""
        n = f" {len(self.shown)}/{len(self.cfg.assets)}" if self.filter_text else ""
        self.query_one("#left-title", Label).update(f"Assets · {self.scope}{s}{n}{f}")
        for pos, lbl in enumerate(self.labels):
            if pos >= len(self.shown):
                break
            i = self.shown[pos]
            st = self.stats.get(i)
            chg = _color_pct(st.change_pct) if st else "-"
            lbl.update(f"{self.cfg.assets[i].symbol:<11.11} {chg}")

    def _setup_text(self) -> str:
        """Content of the info pop-up: version, paths, providers + last run, asset types."""
        lines = [f"[b]asset_vwr[/] v{__version__}",
                 f"[dim]© {__copyright_year__} {__author__} <{__email__}> · {__license__}[/]", ""]
        cfg_path = str(self.cfg.path) if self.cfg.path else "-"
        cache_state = "" if self.cfg.cache_path.exists() else "  [dim](missing)[/]"
        lines.append(f"config  {cfg_path}")
        lines.append(f"cache   {self.cfg.cache_path}{cache_state}")
        lines.append("")
        lines.append("[b]Providers[/]")
        for p in self.cfg.providers.values():
            n = len(self.cfg.assets_for(p.name))
            state = "on" if p.enabled else "[dim]off[/]"
            lines.append(f"[b]{p.name}[/] ({p.type}) {state}, {n} assets")
            lines.append(f"  intervals: {', '.join(p.intervals)}")
            if self.cache:
                s = self.cache.provider_status(p.name)
                if s.last_run:
                    err = f", [red]{s.errors} err[/]" if s.errors else ""
                    part = f" [yellow](partial: {s.symbols}/{n} assets)[/]" if 0 < s.symbols < n else ""
                    lines.append(f"  last run: {fmt_age(s.last_run)} ago, {s.ok} ok{err}{part}")
                    if s.last_error:
                        lines.append(f"  [red]{s.last_error[:80]}[/]")
                else:
                    lines.append("  last run: never")
            else:
                lines.append("  last run: never")
        lines.append("")
        types: Dict[str, int] = {}
        for a in self.cfg.assets:
            types[a.type] = types.get(a.type, 0) + 1
        lines.append(f"[b]Assets[/] {len(self.cfg.assets)}: "
                     + ", ".join(f"{k} {v}" for k, v in sorted(types.items())))
        return "\n".join(lines)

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
            price = fmt_num(st.price, price_digits(a)) if st else "-"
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
            f"scope {self.scope} | {rt} | data age {age} | "
            f"read {time.strftime('%H:%M:%S', time.localtime(self.last_reload))}"
        )

    def _render_table(self) -> None:
        ov = self.query_one("#overview", DataTable)
        ov.clear()
        for i in self.shown:                       # same order as the list (D-017)
            a = self.cfg.assets[i]
            st = self.stats.get(i) or Stats()
            d = price_digits(a)                    # 4 decimals for fx (D-022)
            ov.add_row(a.symbol, ((st.name or a.name) or "")[:24], st.currency or a.currency,
                       fmt_num(st.price, d), _color_pct(st.change_pct), fmt_num(st.high, d),
                       fmt_num(st.low, d), fmt_volume(st.volume if has_volume(a) else None),
                       fmt_age(st.updated))
        if self.selected in self.shown:
            ov.move_cursor(row=self.shown.index(self.selected))
        sc = self.query_one("#scopes", DataTable)
        sc.clear()
        a = self.asset
        self.query_one("#scopes-title", Label).update(f"Scopes: {a.symbol}" if a else "")
        if not (a and self.cache):
            return
        pcfg = self.cfg.providers.get(a.provider)
        d = price_digits(a)
        for scope in SCOPE_KEYS:
            s = compute_stats(self.cache, a, pcfg, scope)
            marker = "> " if scope == self.scope else "  "
            sc.add_row(marker + scope, fmt_num(s.ref, d), fmt_num(s.change, d),
                       _color_pct(s.change_pct), fmt_num(s.high, d), fmt_num(s.low, d),
                       fmt_volume(s.volume if has_volume(a) else None))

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
        await self._sync_list()
        self._render_detail()

    @on(Input.Changed, "#filter")
    async def _filter_changed(self, event: Input.Changed) -> None:
        await self._apply_filter(event.value)

    @on(Input.Submitted, "#filter")
    def _filter_submitted(self) -> None:
        self._restore_focus()

    def _restore_focus(self) -> None:
        """Back to the pane that had focus before '/' (default: the detail pane)."""
        w = self._focus_back
        if w is None or not w.is_attached:
            w = self.query_one("#detail", DetailPane)
        w.focus()

    def action_filter(self) -> None:
        inp = self.query_one("#filter", Input)
        if not isinstance(self.focused, Input):
            self._focus_back = self.focused
        inp.add_class("visible")
        inp.focus()

    async def action_clear_filter(self) -> None:
        inp = self.query_one("#filter", Input)
        if not inp.has_class("visible") and not self.filter_text:
            return
        inp.value = ""
        inp.remove_class("visible")
        await self._apply_filter("")
        self._restore_focus()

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

    def action_page(self, direction: int) -> None:
        self.query_one("#assets", AssetList).action_page(direction)

    def action_jump(self, where: int) -> None:
        self.query_one("#assets", AssetList).action_jump(where)

    def action_toggle_view(self) -> None:
        self.view = "chart" if self.view == "table" else "table"
        self.query_one("#switcher", ContentSwitcher).current = (
            "chart" if self.view == "chart" else "table-view")
        self._render_detail()

    async def action_scope(self, step: int) -> None:
        """'+' widens, '-' narrows the shared scope (list, table and chart)."""
        i = SCOPE_KEYS.index(self.scope)
        new = SCOPE_KEYS[max(0, min(len(SCOPE_KEYS) - 1, i + step))]
        if new != self.scope:
            self.scope = new
            await self.action_reload()

    async def action_sort(self) -> None:
        """'s' cycles the list order: config -> A-Z -> best -> worst -> config (D-017)."""
        self.sort_mode = SORT_MODES[(SORT_MODES.index(self.sort_mode) + 1) % len(SORT_MODES)]
        await self._sync_list()
        self._render_detail()

    def action_info(self) -> None:
        """'i' opens the setup / info pop-up (D-016)."""
        self._open_cache()
        self.push_screen(InfoScreen(self._setup_text()))

    def news_url(self) -> Optional[str]:
        """Search URL for the selected asset (D-024), or None if nothing is selected."""
        a = self.asset
        if a is None:
            return None
        st = self.stats.get(self.selected)
        name = a.name or (st.name if st else "")
        query = news.build_query(a, name, self.cfg.ui.news_query)
        return news.build_url(query, self.cfg.ui.news_url)

    def action_news(self) -> None:
        """'n': open a news search for the selected asset in the browser (D-024)."""
        url = self.news_url()
        if url is None:
            self.notify("No asset selected.", severity="warning")
            return
        opened = False
        if news.has_desktop():
            if news.needs_suspend():          # $BROWSER: maybe a console browser, or WSL
                try:
                    with self.suspend():
                        opened = news.run_browser_env(url)
                except Exception:             # suspend not supported (e.g. headless)
                    opened = news.run_browser_env(url)
            else:                             # WSL: rundll32.exe (D-028), else webbrowser
                opened = news.open_default(url)
        if opened:
            self.notify("Opened news search in the browser.", timeout=3)
            return
        try:
            self.copy_to_clipboard(url)       # OSC 52; silently ignored by some terminals
            copied = True
        except Exception:
            copied = False
        self.push_screen(NoBrowserScreen(url, copied))

    def action_toggle_realtime(self) -> None:
        self.realtime = not self.realtime
        if self.realtime:
            self.rt_timer.resume()
            self.call_later(self.action_reload)
        else:
            self.rt_timer.pause()
        self._render_status()
