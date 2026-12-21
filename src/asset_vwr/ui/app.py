"""Textual two-pane viewer. Reads the SQLite cache only; never calls providers (D-003).

Layout:  [ top bar: status ............................ asset_vwr vX.Y.Z ]   (D-018)
         [ asset list ] [ detail: table | chart ]                          (detail_pane = "right")
         [ footer: key hints ]
CSS is inline (not a .tcss file) so the app also runs from a .pyz (D-007).
One shared time scope drives the list, the table and the chart (D-014).
Setup / info lives in a pop-up screen opened with 'i' (D-016).
Holdings and values (D-032 ... D-037) come from the config and the cached prices; the left
pane width is computed once at startup and stays fixed for the session (D-036).
0.4.1: share column and header in the list (D-039, D-040); the table view shows the
selected asset only: info block + scope table with Value / Value chg (D-041, D-042).
0.5.0: 'e' edit screen for the assets in config.toml (D-044 ... D-050, ui/edit.py);
'f' / 'F' start the collector as a separate process and show its output (D-046).
0.5.1: shorter footer with combined hints "+,- Scope" and "f,F Fetch (all)" (D-053).
0.5.2: the list shows the symbol or the name ('l', click on the column header,
[ui] list_label / name_width; D-054).
0.5.4: 'x' / 'X' exclude assets from the total for the session (D-060); the footer shows
"x,X Exclude" instead of "t RealTime" (D-061).
"""
from __future__ import annotations

import time
from typing import Dict, List, Optional, Set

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
from .. import config_edit, news
from ..analytics import (SCOPE_KEYS, SORT_LABELS, SORT_MODES, Stats, chart_series,
                         compute_stats, fmt_age, fmt_num, fmt_pct, fmt_ts, fmt_volume,
                         has_volume, price_digits, sort_indices)
from ..cache import Cache
from ..config import Config, ConfigError, load_config
from ..fetch import FetchRun, collector_args, find_collector
from ..models import DAILY, Asset
from ..portfolio import (PCT_WIDTH, PRIVATE, SHARE_WIDTH, ListLayout, Value, asset_value,
                         build_rates, fit_label, fit_value, fmt_holdings, fmt_share,
                         fmt_signed_value, fmt_value, list_header, list_layout, rate_used,
                         scope_value, share, total, total_change, without)
from .dialogs import ConfirmScreen, FetchMenuScreen, FetchScreen
from .edit import EditScreen

# Click-only keys of the combined footer hints (D-053). A footer click sends the hint's
# key (Textual FooterKey.on_mouse_down -> simulate_key); these keys are not on normal
# keyboards, so typing never reaches them by accident.
CLICK_SCOPE = "f19"
CLICK_FETCH = "f20"
CLICK_EXCLUDE = "f21"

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
#list-header { padding: 0 1; color: $text-muted; text-style: bold; }
#assets { height: 1fr; min-height: 5; background: transparent; }
#assets > ListItem { padding: 0 1; }
#detail { width: 1fr; border: round $primary-darken-2; }
#detail:focus, #detail:focus-within { border: round $accent; }
#detail-title { padding: 0 1; height: auto; text-style: bold; }
#switcher { height: 1fr; }
#table-view { height: 1fr; }
#scopes-title { padding: 1 1 0 1; text-style: bold; color: $accent; }
#scopes { height: 1fr; }
#chart { height: 1fr; }
"""


def _color_pct(v: Optional[float], width: int = 0) -> str:
    """Coloured Chg %; ``width`` right-aligns it (padding outside the markup)."""
    text = fmt_pct(v)
    pad = " " * max(0, width - len(text))
    if v is None:
        return pad + text
    c = "green" if v > 0 else "red" if v < 0 else "white"
    return f"{pad}[{c}]{text}[/]"


class ListHeader(Label):
    """Column header above the list. A click switches symbol / name, like 'l' (D-054)."""

    async def on_click(self) -> None:
        await self.app.run_action("toggle_label")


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
        Binding("space", "toggle_view", "View"),            # table / chart
        # "+,- Scope" is one footer hint (D-053). The keys stop at 1D / MAX; the hint has its
        # own click-only key (a footer click sends the hint's key), which cycles with wrap.
        Binding("plus,equals_sign", "scope(1)", "+Scope", show=False),
        Binding("minus", "scope(-1)", "-Scope", show=False),
        Binding(CLICK_SCOPE, "scope_cycle", "Scope", key_display="+,-"),
        Binding("s", "sort", "Sort"),
        Binding("n", "news", "News"),
        Binding("r", "reload", "Refresh"),
        Binding("f", "fetch", "Fetch", show=False),  # collector for the selected asset (D-046)
        Binding("F,shift+f", "fetch_all", "Fetch all", key_display="F", show=False),  # asks y/n
        # one hint "f,F Fetch (all)"; a click opens a Selected / All / Cancel pop-up (D-053)
        Binding(CLICK_FETCH, "fetch_menu", "Fetch (all)", key_display="f,F"),
        # one hint "x,X Exclude" (D-061); a click excludes / includes the selected asset like
        # 'x'; 'X' includes all again. The hint replaces "t RealTime"; 't' still works.
        Binding("x", "toggle_exclude", "Exclude", show=False),
        Binding("X,shift+x", "include_all", "Include all", key_display="X", show=False),
        Binding(CLICK_EXCLUDE, "toggle_exclude", "Exclude", key_display="x,X"),
        Binding("t", "toggle_realtime", "RealTime", show=False),     # no footer hint (D-061)
        Binding("p", "toggle_private", "Private"),   # mask holdings / values (D-037)
        Binding("slash", "filter", "Filter"),
        Binding("e", "edit", "Edit"),                # edit screen for the assets (D-044)
        Binding("i", "info", "Info"),            # last: least important (D-029)
        Binding("escape", "clear_filter", "Clear filter", show=False),
        # no footer hint (footer is full, D-053); in Info, README and the palette (D-054)
        Binding("l", "toggle_label", "Symbol / name", show=False),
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
        self.values: Dict[int, Optional[Value]] = {}   # None = no holdings configured
        self.rates: Dict = {}                       # (base, quote) -> fx price (D-034)
        self.total: Optional[float] = None          # portfolio total, base currency (included assets)
        self.excluded: Set[str] = set()             # symbols left out of the total, session only (D-060)
        self.private = cfg.ui.start_private
        self.list_label = cfg.ui.list_label    # "symbol" | "name"; 'l' toggles (D-054)
        self.layout: Optional[ListLayout] = None   # left pane columns, fixed after startup (D-036)
        self.labels: List[Label] = []           # list row position -> label
        self.last_reload = 0.0
        self._focus_back: Optional[Widget] = None   # pane to refocus after the filter
        self.fetch_run: Optional[FetchRun] = None   # last collector run started by f / F

    # --------------------------------------------------------------- layout
    def compose(self) -> ComposeResult:
        yield Horizontal(Static("", id="status"), Static("", id="brand"), id="topbar")
        left = Vertical(
            Label("", id="left-title"),
            Input(placeholder="filter symbol / name", id="filter"),
            ListHeader("", id="list-header"),
            AssetList(*self._list_items(), id="assets"),
            id="left",
        )
        detail = DetailPane(
            Static("", id="detail-title"),
            ContentSwitcher(
                Vertical(                      # selected asset only (D-041)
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
        # compact; 12 hints + the ^p palette hint fit in about 136 columns (D-053, D-061)
        yield Footer(compact=True)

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
        self._start_theme()
        self.query_one("#brand", Static).update(f"asset_vwr v{__version__}")
        sc = self.query_one("#scopes", DataTable)
        sc.can_focus = False
        sc.add_columns("Scope", "Ref", "Change", "Chg %", "High", "Low", "Volume",
                       f"Value {self.cfg.base_currency}", "Value chg")
        self.rt_timer = self.set_interval(self.cfg.ui.realtime_interval, self.action_reload, pause=True)
        self.query_one("#detail", DetailPane).focus()      # start focus: detail pane (D-019)
        await self.action_reload()

    # ---------------------------------------------------------------- theme
    def _start_theme(self) -> None:
        """[ui] theme at startup; afterwards every pick in the palette is saved (D-055)."""
        name = self.cfg.ui.theme
        if name in self.available_themes:
            self.theme = name
        else:
            self.notify(f"Unknown theme {name!r} in [ui] theme; using {self.theme!r}.",
                        severity="warning", timeout=8)
        self.theme_changed_signal.subscribe(self, self._theme_changed)

    def _theme_changed(self, theme) -> None:
        name = theme.name
        if name == self.cfg.ui.theme:
            return
        self.cfg.ui.theme = name
        path = self.cfg.path
        if path is None or not path.exists():
            return                               # built-in defaults: nothing to save into
        try:
            config_edit.save_ui_theme(path, name)
        except Exception as exc:                 # read-only file, invalid config on disk …
            self.notify(f"Theme not saved to {path.name}: {exc}", severity="error", timeout=8)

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
        self._compute_values()
        if self.layout is None:
            self._size_list()         # once per session (D-036)
        await self._sync_list()       # best/worst/value order may change with new data
        self._render_detail()

    def _compute_values(self) -> None:
        """Holdings x current price, converted with the cached fx pairs (D-033, D-034)."""
        assets = self.cfg.assets
        rates = build_rates(assets, {i: st.price for i, st in self.stats.items()})
        self.rates = rates
        self.values = {}
        for i, a in enumerate(assets):
            st = self.stats.get(i) or Stats()
            self.values[i] = asset_value(a, st.price, st.currency or a.currency,
                                         self.cfg.base_currency, rates)
        self.total = total(self._included().values())[0]

    def _excluded_idx(self) -> Set[int]:
        """cfg.assets indices of the assets excluded with 'x' (D-060)."""
        return {i for i, a in enumerate(self.cfg.assets) if a.symbol in self.excluded}

    def _included(self) -> Dict[int, Optional[Value]]:
        """Values of the assets that count for the total, the total change and the shares."""
        return without(self.values, self._excluded_idx())

    def _size_list(self) -> None:
        """Fix the left pane width from content (or [ui] list_width). Called once."""
        vals = [v.base_value if v else None for v in self.values.values()]
        held = [v for v in self.values.values() if v is not None]
        if held and all(v.base_value is None for v in held):
            vals = [0.0]              # holdings but nothing convertible yet: keep the column
        labels = self._labels()
        self.layout = list_layout([labels[i] for i in range(len(self.cfg.assets))], vals,
                                  self.size.width, self.cfg.ui.list_width)
        self.query_one("#left").styles.width = self.layout.width

    # ---------------------------------------------------------- list order
    def _compute_shown(self) -> List[int]:
        """Filtered (D-015) and sorted (D-017) cfg.assets indices, in list order."""
        needle = self.filter_text.lower()
        idx = [
            i for i, a in enumerate(self.cfg.assets)
            if not needle or needle in a.symbol.lower() or needle in a.name.lower()
            or needle in ((self.stats.get(i) or Stats()).name or "").lower()
        ]
        return sort_indices(self.cfg.assets, self.stats, idx, self.sort_mode, self.values,
                            self._labels())

    def _labels(self) -> Dict[int, str]:
        """Text of the list's first column per asset index (D-054): the symbol, or the
        name (config name, else the cached provider name, else the symbol) capped at
        [ui] name_width."""
        assets = self.cfg.assets
        if self.list_label != "name":
            return {i: a.symbol for i, a in enumerate(assets)}
        out = {}
        for i, a in enumerate(assets):
            st = self.stats.get(i)
            name = a.name or (st.name if st else "") or a.symbol
            out[i] = fit_label(name, self.cfg.ui.name_width)
        return out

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
        lay = self.layout or ListLayout(40, 11, 0)
        sw, vw = lay.symbol, lay.value
        head = "Name" if self.list_label == "name" else "Symbol"
        self.query_one("#list-header", Label).update(escape(list_header(lay, self.scope, head)))
        texts = self._labels()
        for pos, lbl in enumerate(self.labels):
            if pos >= len(self.shown):
                break
            i = self.shown[pos]
            st = self.stats.get(i)
            chg = _color_pct(st.change_pct if st else None, PCT_WIDTH)
            text = texts[i]
            if len(text) > sw:                   # pane narrower than the label
                text = fit_label(text, sw) if self.list_label == "name" else text[:sw]
            row = f"{escape(f'{text:<{sw}}')} {chg}"
            if vw:
                row += " " + self._list_value(i, vw) + " " + self._list_share(i)
            lbl.update(row)

    def _list_share(self, i: int) -> str:
        """Share cell: % of the portfolio total (D-039); masked when private. Shares are
        relative to the total of the included assets; an excluded asset has none (D-060)."""
        v = self.values.get(i)
        if self.cfg.assets[i].symbol in self.excluded:
            return f"[dim]{'-':>{SHARE_WIDTH}}[/]"
        if v is None:
            text = "-"
        elif self.private:
            text = PRIVATE
        elif v.base_value is None:
            text = "?"
        else:
            text = fmt_share(share(v, self.total))
        text = f"{text:>{SHARE_WIDTH}}"
        return f"[dim]{text}[/]" if v is None or v.base_value is None else text

    def _list_value(self, i: int, width: int) -> str:
        """Value cell of the list: base currency, '?' if not convertible, '-' if no holdings,
        'excl.' if excluded from the total (D-060; also in privacy mode and without holdings)."""
        v = self.values.get(i)
        if self.cfg.assets[i].symbol in self.excluded:
            return f"[yellow]{'excl.':>{width}}[/]"
        if v is None:
            text = "-"
        elif self.private:
            text = PRIVATE
        elif v.base_value is None:
            text = "?"
        else:
            text = fit_value(v.base_value, width)
        text = f"{text:>{width}}"
        return f"[dim]{text}[/]" if v is None or v.base_value is None else text

    def _position_line(self) -> str:
        """'10 × 183.45 USD = 1,834.50 USD ≈ 1,702.10 EUR · 15.3% of portfolio' (D-041)."""
        v = self.values.get(self.selected)
        a = self.asset
        if v is None or a is None:
            return ""
        base = self.cfg.base_currency
        ccy = v.currency or "?"
        same = v.currency and v.currency.upper() == base
        label = "[dim]Position[/]  "
        price = f"{fmt_num(v.price, price_digits(a))} {ccy}"
        if self.private:
            right = f"{PRIVATE} {base}" if same else f"{PRIVATE} {ccy} ≈ {PRIVATE} {base}"
            tail = "" if a.symbol in self.excluded else f" · {PRIVATE}"     # no share (D-060)
            return f"{label}{PRIVATE} × {price} = {right}{tail}"
        if v.price is None:
            return f"{label}{fmt_holdings(v.holdings)}  [dim](no price yet)[/]"
        left = f"{label}{fmt_holdings(v.holdings)} × {price}"
        if v.base_value is None:
            return (f"{left} = {fmt_num(v.native, 2)} {ccy} ≈ [yellow]? {base}[/] "
                    f"[dim]({v.reason})[/]")
        pct = fmt_share(share(v, self.total))
        if a.symbol in self.excluded:            # real value shown, but no share (D-060)
            pct = ""
        else:
            pct = f" · {pct} of portfolio"
        if same:
            return f"{left} = [b]{fmt_num(v.base_value, 2)} {base}[/]{pct}"
        return (f"{left} = {fmt_num(v.native, 2)} {ccy} ≈ [b]{fmt_num(v.base_value, 2)} {base}[/]"
                f"{pct}")

    def _detail_block(self, a: Asset, st: Optional[Stats]) -> str:
        """Info block of the selected asset, shown above table and chart (D-041)."""
        name = (st.name if st else "") or a.name
        ccy = (st.currency if st else "") or a.currency
        remote = f" ({a.remote_symbol})" if a.remote_symbol != a.symbol else ""
        parts = [a.type, (st.exchange if st else ""), ccy, f"{a.provider}{remote}"]
        meta = " · ".join(escape(p) for p in parts if p)
        lines = []
        if a.symbol in self.excluded:            # prominent, above everything else (D-060)
            lines.append("[b black on yellow] EXCLUDED FROM TOTAL [/]  [dim](x to include)[/]")
        lines.append(f"[b]{escape(a.symbol)}[/]  {escape(name)}  [dim]{meta}[/]")
        price = fmt_num(st.price, price_digits(a)) if st else "-"
        chg = _color_pct(st.change_pct) if st else "-"
        age = fmt_age(st.updated) if st and st.updated else "-"
        lines.append(f"[dim]Price[/]     [b]{price}[/] {ccy}   {chg} ({self.scope})   "
                     f"[dim]data age {age}[/]")
        pos = self._position_line()
        if pos:
            lines.append(pos)
            v = self.values.get(self.selected)
            fx = rate_used(v.currency, self.cfg.base_currency, self.rates) if v else None
            if fx:
                lines.append(f"[dim]FX[/]        {fx[0]} {fmt_num(fx[1], 4)}")
        return "\n".join(lines)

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
        held = sum(1 for a in self.cfg.assets if a.holdings is not None)
        lines.append(f"holdings: {held} assets, base currency {self.cfg.base_currency}")
        lines.append("")
        lines.append("[b]More keys[/] (not in the footer)")
        lines.append(f"  l       list shows symbol / name (now: {self.list_label}; "
                     "also: click the column header)")
        lines.append("  t       real-time mode: re-read the cache every "
                     f"{self.cfg.ui.realtime_interval:g} s (now: {'on' if self.realtime else 'off'})")
        lines.append("  Tab     switch focus between the panes")
        lines.append("  Esc     restore a maximized pane / clear the filter")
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
            title.update(self._detail_block(a, st))
        self._render_status()
        if self.view == "table":
            self._render_table()
        else:
            self._render_chart()

    def _render_status(self) -> None:
        rt = f"[green]RT {self.cfg.ui.realtime_interval:g}s[/]" if self.realtime else "RT off"
        st = self.stats.get(self.selected)
        age = fmt_age(st.updated) if st and st.updated else "-"
        tot, excluded = total(self._included().values())
        extra = ""
        if tot is not None:
            amount = PRIVATE if self.private else fmt_value(tot)
            excl = f" ({excluded} excl.)" if excluded else ""
            extra = f" | total {amount} {self.cfg.base_currency}{excl}{self._total_change()}"
        elif any(v is not None for v in self.values.values()):   # held, but all excluded
            extra = " | total: all assets excluded"
        if self.excluded:                        # only a hint; details in list and pane (D-060)
            extra += " | [yellow]excluded[/]"
        if self.private:
            extra += " | [yellow]private[/]"
        if self.fetch_run is not None and self.fetch_run.running:
            extra += f" | [yellow]fetching {escape(self.fetch_run.label)} …[/]"
        self.query_one("#status", Static).update(
            f"scope {self.scope} | {rt} | data age {age} | "
            f"read {time.strftime('%H:%M:%S', time.localtime(self.last_reload))}{extra}"
        )

    def _total_change(self) -> str:
        """'  +10,000 EUR (+7.0%) 5D' next to the total (D-056); masked when private."""
        refs = {i: st.ref for i, st in self.stats.items()}
        diff, start, excluded = total_change(self._included(), refs, self.cfg.base_currency,
                                             self.rates)
        if diff is None:
            return ""
        base = self.cfg.base_currency
        if self.private:
            return f"  {PRIVATE} {base} ({PRIVATE}) {self.scope}"
        pct = f" ({diff / start * 100:+.1f}%)" if start else ""
        c = "green" if diff > 0.5 else "red" if diff < -0.5 else "white"
        excl = f" [dim]({excluded} excl.)[/]" if excluded else ""
        return f"  [{c}]{fmt_signed_value(diff)} {base}{pct}[/] {self.scope}{excl}"

    def _render_table(self) -> None:
        sc = self.query_one("#scopes", DataTable)
        sc.clear()
        a = self.asset
        self.query_one("#scopes-title", Label).update(f"Scopes: {a.symbol}" if a else "")
        if not (a and self.cache):
            return
        pcfg = self.cfg.providers.get(a.provider)
        d = price_digits(a)
        v = self.values.get(self.selected)
        for scope in SCOPE_KEYS:
            s = compute_stats(self.cache, a, pcfg, scope)
            marker = "> " if scope == self.scope else "  "
            val, chg = self._scope_value_cells(v, s.ref)
            sc.add_row(marker + scope, fmt_num(s.ref, d), fmt_num(s.change, d),
                       _color_pct(s.change_pct), fmt_num(s.high, d), fmt_num(s.low, d),
                       fmt_volume(s.volume if has_volume(a) else None), val, chg)

    def _scope_value_cells(self, v: Optional[Value], ref: Optional[float]):
        """Value at scope start (current holdings x Ref, today's fx) and the change since (D-042)."""
        if v is None:
            return "-", "-"
        if self.private:
            return PRIVATE, PRIVATE
        if v.base_value is None:
            return "?", "?"
        start = scope_value(v, ref, self.cfg.base_currency, self.rates)
        if start is None:
            return "-", "-"
        diff = v.base_value - start
        c = "green" if diff > 0.5 else "red" if diff < -0.5 else "white"
        return fmt_value(start), f"[{c}]{fmt_signed_value(diff)}[/]"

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

    async def action_scope_cycle(self) -> None:
        """Click on the "+,- Scope" footer hint: next scope, MAX wraps to 1D (D-053)."""
        i = SCOPE_KEYS.index(self.scope)
        self.scope = SCOPE_KEYS[(i + 1) % len(SCOPE_KEYS)]
        await self.action_reload()

    async def action_scope(self, step: int) -> None:
        """'+' widens, '-' narrows the shared scope (list, table and chart)."""
        i = SCOPE_KEYS.index(self.scope)
        new = SCOPE_KEYS[max(0, min(len(SCOPE_KEYS) - 1, i + step))]
        if new != self.scope:
            self.scope = new
            await self.action_reload()

    async def action_sort(self) -> None:
        """'s' cycles the list order: config -> A-Z -> best -> worst -> value -> config (D-017, D-035)."""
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

    async def action_toggle_label(self) -> None:
        """'l' or a click on the column header: list shows symbol <-> name (D-054).
        The left pane is sized again for the new labels; the config is not changed."""
        self.list_label = "name" if self.list_label == "symbol" else "symbol"
        if self.stats or self.values:
            self._size_list()
        await self._sync_list()                  # A-Z order follows the shown label

    def action_toggle_private(self) -> None:
        """'p' masks holdings, values, shares and the total; prices and % stay visible (D-037)."""
        self.private = not self.private
        self._render_list()
        self._render_detail()

    def action_toggle_exclude(self) -> None:
        """'x' or a click on "x,X Exclude": the selected asset is left out of the total,
        the total change and the shares, or counted again (D-060). Session only."""
        a = self.asset
        if a is None:
            self.notify("No asset selected.", severity="warning")
            return
        if a.symbol in self.excluded:
            self.excluded.discard(a.symbol)
        else:
            self.excluded.add(a.symbol)
        self._exclusion_changed()

    def action_include_all(self) -> None:
        """'X': every asset counts for the total again (D-060)."""
        if self.excluded:
            self.excluded.clear()
            self._exclusion_changed()

    def _exclusion_changed(self) -> None:
        """Total and shares change; the list order does not (value sort uses real values)."""
        self.total = total(self._included().values())[0]
        self._render_list()
        self._render_detail()

    def action_toggle_realtime(self) -> None:
        self.realtime = not self.realtime
        if self.realtime:
            self.rt_timer.resume()
            self.call_later(self.action_reload)
        else:
            self.rt_timer.pause()
        self._render_status()

    # ------------------------------------------------------ fetch (D-046)
    def _fetch_busy(self) -> bool:
        """One run at a time: a second f / F shows the running one."""
        run = self.fetch_run
        if run is not None and run.running:
            self.notify("A fetch is already running; showing its output.", severity="warning",
                        timeout=3)
            self.push_screen(FetchScreen(run))
            return True
        return False

    def _collector(self) -> Optional[List[str]]:
        base = find_collector(self.cfg.collector_cmd)
        if base is None:
            self.notify("Collector not available: asset_vwr-collect was not found next to "
                        "this Python or on PATH. Set [general] collector_cmd in the config.",
                        severity="error", timeout=8)
        return base

    def start_fetch(self, symbols: Optional[List[str]], label: str) -> None:
        """Run the collector as a separate process; the viewer itself never fetches (D-003)."""
        if self._fetch_busy():
            return
        base = self._collector()
        if base is None:
            return
        run = FetchRun(collector_args(base, self.cfg.path, symbols), label)
        self.fetch_run = run
        run.running = True                       # top bar shows it before the worker starts
        self.run_worker(self._run_fetch(run), group="fetch", exit_on_error=False)
        self.push_screen(FetchScreen(run))
        self._render_status()

    async def _run_fetch(self, run: FetchRun) -> None:
        await run.run()
        self._render_status()
        if isinstance(self.screen, FetchScreen) and self.screen.fetch_run is run:
            self.screen.update_result()          # at once, not with the next timer tick
        await self.action_reload()               # new data shows at once
        self.notify(f"Fetch {run.label}: {run.result}", timeout=5,
                    severity="information" if run.ok else "error")

    def action_fetch(self) -> None:
        """'f': fetch the selected asset (asset_vwr-collect -a SYMBOL)."""
        if self._fetch_busy():
            return
        a = self.asset
        if a is None:
            self.notify("No asset selected.", severity="warning")
            return
        self.start_fetch([a.symbol], a.symbol)

    def action_fetch_menu(self) -> None:
        """Click on the "f,F Fetch (all)" footer hint: Selected / All / Cancel (D-053).

        "All" starts at once: choosing it in this pop-up is the confirmation.
        """
        if self._fetch_busy() or self._collector() is None:
            return
        a = self.asset

        def done(choice: Optional[str]) -> None:
            if choice == "selected" and a is not None:
                self.start_fetch([a.symbol], a.symbol)
            elif choice == "all":
                self.start_fetch(None, "all assets")

        self.push_screen(FetchMenuScreen(a.symbol if a else None, len(self.cfg.assets)), done)

    def action_fetch_all(self) -> None:
        """'F': fetch all assets, after a confirmation (Yahoo rate-limits busy clients)."""
        if self._fetch_busy() or self._collector() is None:
            return
        n = len(self.cfg.assets)

        def done(yes: Optional[bool]) -> None:
            if yes:
                self.start_fetch(None, "all assets")

        self.push_screen(ConfirmScreen(
            f"Fetch all {n} assets now?\n\nRuns asset_vwr-collect once for the whole config, "
            "like cron does. Yahoo rate-limits clients that fetch too often.", "Fetch all"), done)

    # ------------------------------------------------------- edit (D-044)
    def action_edit(self) -> None:
        """'e': edit screen for the [[assets]] entries of config.toml."""
        path = self.cfg.path
        if path is None or not path.exists():
            self.notify("No config file to edit.", severity="error")
            return
        try:
            text = config_edit.read_text(path)
            rows = config_edit.read_rows(text, list(self.cfg.providers))
        except Exception as exc:                 # unreadable file, inline assets, bad TOML
            self.notify(f"Cannot edit {path}: {exc}", severity="error", timeout=8)
            return
        sym = self.asset.symbol if self.asset else None     # same asset as in the viewer (D-058)
        self.push_screen(EditScreen(self.cfg, path, text, rows, select=sym), self._edit_done)

    async def _edit_done(self, result: Optional[config_edit.SaveResult]) -> None:
        if result is None:
            return
        try:
            cfg = load_config(self.cfg.path)
        except ConfigError as exc:               # pragma: no cover - checked before saving
            self.notify(f"Saved, but the config does not load: {exc}", severity="error")
            return
        await self.apply_config(cfg)
        bak = config_edit.backup_path(result.path).name
        self.notify(f"Saved {result.path.name} (previous version: {bak}).", timeout=4)
        for w in result.warnings:
            self.notify(w, severity="warning", timeout=8)
        new = [s for s in result.fetch_symbols if any(a.symbol == s for a in cfg.assets)]
        if not new or find_collector(cfg.collector_cmd) is None:
            return

        def done(yes: Optional[bool]) -> None:
            if yes:
                self.start_fetch(new, ", ".join(new) if len(new) <= 3 else f"{len(new)} assets")

        self.push_screen(ConfirmScreen(
            f"Fetch now?\n\nNew or renamed: {escape(', '.join(new))}\n"
            "(otherwise they get data with the next collector run)", "Fetch now"), done)

    async def apply_config(self, cfg: Config) -> None:
        """Use a config saved by the edit screen. The selection follows the asset; the left
        pane is sized again, once, for the new assets (D-050)."""
        sym = self.asset.symbol if self.asset else None
        self.cfg = cfg
        # exclusions follow the symbol; deleted (or renamed) assets drop out (D-060)
        self.excluded &= {a.symbol for a in cfg.assets}
        self.selected = next((i for i, a in enumerate(cfg.assets) if a.symbol == sym), 0)
        self.shown = []                          # forces a rebuild of the list
        self.stats, self.values = {}, {}
        self.layout = None
        await self.action_reload()
