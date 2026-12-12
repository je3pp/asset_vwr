"""Small pop-ups shared by the viewer and the edit screen (0.5.0).

* ``ConfirmScreen``  yes / no question; ``y`` / ``Enter`` = yes, ``n`` / ``Esc`` = no.
* ``FetchScreen``    live output of a collector run started with ``f`` / ``F`` (D-046).
* ``FetchMenuScreen`` Selected / All / Cancel, opened by a click on the footer hint
  "f,F Fetch (all)" (0.5.1, D-053).

CSS is inline (no .tcss file) so the viewer also runs from a .pyz (D-007).
"""
from __future__ import annotations

from textual.app import ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical
from textual.screen import ModalScreen
from textual.widgets import Button, Label, Log, Static

from ..fetch import FetchRun


class ConfirmScreen(ModalScreen):
    """Dismisses with True (yes) or False (no)."""

    DEFAULT_CSS = """
    ConfirmScreen { align: center middle; }
    #confirm-box { width: auto; min-width: 40; max-width: 90; height: auto;
                   border: round $warning; background: $surface; padding: 0 1; }
    #confirm-title { text-style: bold; color: $warning; }
    #confirm-text { padding: 1 0; }
    #confirm-hint { color: $text-muted; }
    """
    BINDINGS = [Binding("y,enter", "answer(True)", "Yes"),
                Binding("n,escape,q", "answer(False)", "No")]

    def __init__(self, text: str, title: str = "Confirm"):
        super().__init__()
        self.text = text
        self.title_text = title

    def compose(self) -> ComposeResult:
        with Vertical(id="confirm-box"):
            yield Label(self.title_text, id="confirm-title")
            yield Static(self.text, id="confirm-text")
            yield Label("y / Enter: yes    n / Esc: no", id="confirm-hint")

    def action_answer(self, yes: bool) -> None:
        self.dismiss(yes)


class FetchMenuScreen(ModalScreen):
    """Mouse entry to fetching (D-053). Dismisses with "selected", "all" or None.

    Keys work too: ``f`` / ``s`` = selected, ``F`` / ``a`` = all, ``Esc`` / ``n`` / ``q`` = cancel.
    """

    DEFAULT_CSS = """
    FetchMenuScreen { align: center middle; }
    #fmenu-box { width: auto; min-width: 44; max-width: 90; height: auto;
                 border: round $accent; background: $surface; padding: 0 1; }
    #fmenu-title { text-style: bold; color: $accent; }
    #fmenu-text { padding: 1 0; }
    #fmenu-buttons { height: auto; width: auto; }
    #fmenu-buttons Button { margin: 0 1 0 0; }
    """
    BINDINGS = [Binding("f,s", "choose('selected')", "Selected"),
                Binding("F,shift+f,a", "choose('all')", "All"),
                Binding("escape,n,q", "choose(None)", "Cancel")]

    def __init__(self, symbol, n_assets: int):
        super().__init__()
        self.symbol = symbol
        self.n_assets = n_assets

    def compose(self) -> ComposeResult:
        with Vertical(id="fmenu-box"):
            yield Label("Fetch", id="fmenu-title")
            yield Static("Run asset_vwr-collect now for the selected asset or for all "
                         f"{self.n_assets} assets.", id="fmenu-text")
            with Horizontal(id="fmenu-buttons"):
                yield Button(f"Selected ({self.symbol})" if self.symbol else "Selected",
                             id="fmenu-selected", variant="primary",
                             disabled=self.symbol is None)
                yield Button("All", id="fmenu-all")
                yield Button("Cancel", id="fmenu-cancel")

    def on_button_pressed(self, event: Button.Pressed) -> None:
        event.stop()
        self.dismiss({"fmenu-selected": "selected", "fmenu-all": "all"}.get(event.button.id))

    def action_choose(self, choice) -> None:
        if choice == "selected" and self.symbol is None:
            self.app.bell()
            return
        self.dismiss(choice)


class FetchScreen(ModalScreen):
    """Collector output, streamed while it runs (D-046).

    Closing it does not stop the run: the top bar shows ``fetching …`` and ``f`` / ``F``
    reopen this pop-up with the output so far. Quitting the viewer stops the run.
    """

    DEFAULT_CSS = """
    FetchScreen { align: center middle; }
    #fetch-box { width: 90%; max-width: 140; height: 80%;
                 border: round $accent; background: $surface; padding: 0 1; }
    #fetch-title { text-style: bold; color: $accent; }
    #fetch-cmd { color: $text-muted; }
    #fetch-log { height: 1fr; border: none; }
    #fetch-result { text-style: bold; }
    #fetch-hint { color: $text-muted; }
    """
    BINDINGS = [Binding("escape,enter,q", "close", "Close")]

    def __init__(self, run: FetchRun):
        super().__init__()
        self.fetch_run = run

    def compose(self) -> ComposeResult:
        with Vertical(id="fetch-box"):
            yield Label(f"Fetch: {self.fetch_run.label}", id="fetch-title")
            yield Label(" ".join(self.fetch_run.args), id="fetch-cmd", markup=False)
            yield Log(id="fetch-log", highlight=False)
            yield Label("", id="fetch-result")
            yield Label("Esc / Enter / q: close (a running fetch continues; f reopens this)",
                        id="fetch-hint")

    def on_mount(self) -> None:
        log = self.query_one("#fetch-log", Log)
        for line in self.fetch_run.lines:
            log.write_line(line)
        self.fetch_run.listener = self._line
        self._shown = None
        self.update_result()
        self.set_interval(0.25, self.update_result)

    def _line(self, line: str) -> None:
        self.query_one("#fetch-log", Log).write_line(line)

    def update_result(self) -> None:
        text = self.fetch_run.result
        if text == self._shown:
            return
        self._shown = text
        if self.fetch_run.running:
            markup = f"[yellow]{text}[/]"
        elif self.fetch_run.ok and not text.startswith("skipped"):
            markup = f"[green]{text}[/]"
        else:
            markup = f"[red]{text}[/]"
        self.query_one("#fetch-result", Label).update(markup)

    def on_unmount(self) -> None:
        if self.fetch_run.listener == self._line:
            self.fetch_run.listener = None

    def action_close(self) -> None:
        self.dismiss()
