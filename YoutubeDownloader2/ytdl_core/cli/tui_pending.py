"""Review audit requests from the terminal dashboard."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from rich.text import Text
from textual import on
from textual.app import ComposeResult
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Select, Static, TabbedContent, TabPane

from ..matching import rule_key
from ..utils import normalize_title
from .inputs import songs_from_json
from ..pending_review import RESOLUTIONS, AuditRequest, PendingReviewStore, Resolution
from .pending_export import SongProposal, export_song_proposal, prepare_song_proposal
from .tui_session import History

STATE_FILTERS = {
    "all": "Todos los estados",
    "pending": "Sin revisar",
    "deferred": "Aplazadas",
    "resolved": "Resueltas",
}
VIEW_PREFERENCE = "pending_audit_view"


class ResolutionEditor(ModalScreen[Resolution | None]):
    BINDINGS = [
        ("escape", "cancel", "Volver"),
        ("ctrl+s", "save_current", "Guardar"),
        ("ctrl+enter", "advance", "Guardar y seguir"),
    ]
    DEFAULT_CSS = """
    ResolutionEditor { align:center middle; background:$background 70%; }
    ResolutionEditor #resolution-form {
        width:72; max-width:96%; height:auto; padding:1 2; background:$surface;
        border:round $accent;
    }
    ResolutionEditor #resolution-title, ResolutionEditor #resolution-error, ResolutionEditor #duplicate { height:auto; }
    ResolutionEditor #duplicate {color:$warning;}
    ResolutionEditor #resolution-error { color:$error; }
    ResolutionEditor #resolution-form > Horizontal { height:1; margin-top:1; }
    ResolutionEditor #resolution-form Button { padding:0; text-wrap:nowrap; }
    ResolutionEditor #resolution-form > #resolution-track { height:4; margin-top:0; }
    ResolutionEditor #resolution-track > Vertical { width:1fr; }
    ResolutionEditor #resolution-track > Vertical > Static { height:1; }
    """

    def __init__(
        self,
        entry: AuditRequest,
        current: Resolution,
        store: PendingReviewStore,
        *,
        status=None,
        existing=(),
    ):
        super().__init__()
        self.entry = entry
        self.current = current
        self.initial = status or current.status
        self.existing = existing
        self.advance = False
        self.store = store

    def compose(self) -> ComposeResult:
        artist, song = self.current.identified_track(self.entry)
        with Vertical(id="resolution-form"):
            yield Static(
                Text(f"{self.entry.song} · {self.entry.artist}", style="bold"),
                id="resolution-title",
            )
            yield Select(
                [(label, status) for status, label in RESOLUTIONS.items()],
                value=self.initial,
                allow_blank=False,
                id="resolution-status",
            )
            with Horizontal(id="resolution-track"):
                with Vertical():
                    yield Static("Artista identificado")
                    yield Input(artist, id="resolution-artist")
                with Vertical():
                    yield Static("Título identificado")
                    yield Input(song, id="resolution-song")
            yield Input(
                self.current.note,
                placeholder="Anota la pista, referencia o motivo",
                id="resolution-note",
            )
            yield Static(id="duplicate")
            yield Static(id="resolution-error")
            with Horizontal():
                yield Button("Volver · Esc", id="resolution-cancel")
                yield Button("Guardar · Ctrl+S", id="resolution-save")
                yield Button("Seguir · Ctrl+Intro", id="resolution-next", variant="success")

    def on_mount(self) -> None:
        self.update_track()

    @on(Select.Changed, "#resolution-status")
    def status_changed(self, event: Select.Changed) -> None:
        event.stop()
        self.update_track()

    def update_track(self):
        active = self.query_one("#resolution-status", Select).value == "identified"
        self.query_one("#resolution-track").display = active
        key = rule_key(
            *(
                self.query_one("#resolution-" + field, Input).value.strip()
                for field in ("artist", "song")
            )
        )
        self.query_one("#duplicate", Static).update(
            "Ya figura en la lista o en otra propuesta. Se omitirá al exportar."
            if active and key in self.existing
            else ""
        )

    @on(Input.Changed)
    def input_changed(self, event: Input.Changed) -> None:
        event.stop()
        self.update_track()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#resolution-cancel")
    def cancel_button(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_cancel()

    def action_save_current(self):
        self.query_one("#resolution-save", Button).press()

    def action_advance(self):
        self.query_one("#resolution-next", Button).press()

    @on(Button.Pressed, "#resolution-next")
    @on(Button.Pressed, "#resolution-save")
    @on(Input.Submitted)
    def save(self, event: Button.Pressed | Input.Submitted) -> None:
        event.stop()
        status = str(self.query_one("#resolution-status", Select).value)
        note = self.query_one("#resolution-note", Input).value.strip()
        error = self.query_one("#resolution-error", Static)
        if status in ("identified", "linked") and not note:
            error.update("Indica qué pista identificaste o cuál ya está en la lista.")
            self.query_one("#resolution-note", Input).focus()
            return
        artist = song = ""
        if status == "identified":
            artist = self.query_one("#resolution-artist", Input).value.strip()
            song = self.query_one("#resolution-song", Input).value.strip()
            if not artist or not song:
                error.update("Indica el artista y el título para la propuesta.")
                return
        resolution = Resolution(status, note, artist, song)
        try:
            self.store.save(self.entry.number, resolution)
        except sqlite3.Error as exc:
            error.update(Text(f"No se pudo guardar la resolución · {exc}"))
            return
        self.advance = isinstance(event, Button.Pressed) and event.button.id == "resolution-next"
        self.dismiss(resolution)


class ProposalPreview(ModalScreen[None]):
    BINDINGS = [("escape", "back", "Volver"), ("enter", "export", "Confirmar exportación")]
    DEFAULT_CSS = """
    ProposalPreview { background:$background; padding:0 1; }
    ProposalPreview #proposal-heading { height:1; color:$accent; text-style:bold; }
    ProposalPreview TabbedContent, ProposalPreview ContentSwitcher, ProposalPreview TabPane, ProposalPreview VerticalScroll {
        height:1fr;
    }
    ProposalPreview VerticalScroll { padding:0 1; background:$surface; }
    ProposalPreview > Horizontal { height:1; }
    """

    def __init__(self, proposal: SongProposal, output: Path):
        super().__init__()
        self.proposal = proposal
        self.output = output

    def compose(self) -> ComposeResult:
        proposal = self.proposal
        additions = Text()
        for artist, title in proposal.additions:
            additions.append(title, style="bold").append(f" · {artist}\n")
        duplicates = Text()
        for track in proposal.duplicates:
            reason = (
                f"Ya en {proposal.source.name}" if track.in_base else "Repetida en la propuesta"
            )
            duplicates.append(track.title, style="bold").append(f" · {track.artist}\n")
            duplicates.append(f"  {reason}\n", style="dim")

        yield Static(Text(f"Vista previa de {proposal.source.name}"), id="proposal-heading")
        initial = "proposal-additions" if proposal.additions else "proposal-duplicates"
        with TabbedContent(initial=initial, id="proposal-tabs"):
            with TabPane(f"Se añadirán ({len(proposal.additions)})", id="proposal-additions"):
                with VerticalScroll():
                    yield Static(additions or "No hay canciones nuevas.", id="proposal-added-list")
            with TabPane(f"Duplicadas ({len(proposal.duplicates)})", id="proposal-duplicates"):
                with VerticalScroll():
                    yield Static(
                        duplicates or "No hay canciones duplicadas.", id="proposal-duplicate-list"
                    )
        with Horizontal():
            yield Button("Volver · Esc", id="proposal-back")
            yield Button(
                "Confirmar exportación · Intro",
                id="proposal-confirm",
                variant="success",
                disabled=not proposal.additions,
            )

    @on(Button.Pressed, "#proposal-back")
    def back_button(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_back()

    def action_back(self) -> None:
        self.dismiss(None)

    def action_export(self):
        self.query_one("#proposal-confirm", Button).press()

    @on(Button.Pressed, "#proposal-confirm")
    def confirm(self, event: Button.Pressed) -> None:
        event.stop()
        try:
            path = export_song_proposal(self.proposal, self.output)
        except (OSError, ValueError) as exc:
            self.notify(str(exc), title="Propuesta sin exportar", severity="warning", timeout=8)
            return
        summary = (
            f"Altas propuestas {len(self.proposal.additions)} · "
            f"duplicados omitidos {len(self.proposal.duplicates)}"
        )
        self.dismiss(None)
        self.notify(f"{summary}\n{path.resolve()}", title="Propuesta exportada", timeout=10)


class PendingInbox(ModalScreen[None]):
    BINDINGS = [
        ("escape", "back", "Volver"),
        ("slash", "search", "Buscar"),
        ("f", "pending", "Sin revisar"),
        ("e", "export", "Exportar"),
        ("c", "copy_links", "Copiar referencias"),
        ("i", "resolve('identified')", "Identificada"),
        ("l", "resolve('linked')", "En lista"),
        ("x", "resolve('dismissed')", "Descartar"),
        ("s", "resolve('deferred')", "Aplazar"),
    ]
    DEFAULT_CSS = """
    PendingInbox { background:$background; padding:0 1; }
    PendingInbox #pending-search {display:none;}
    PendingInbox #pending-keys {height:1; color:$text-muted;}
    PendingInbox #pending-heading { height:1; color:$accent; text-style:bold; }
    PendingInbox #pending-filters { height:3; }
    PendingInbox #pending-reason { width:2fr; }
    PendingInbox #pending-state { width:1fr; }
    PendingInbox #pending-count { height:1; color:$text-muted; }
    PendingInbox #pending-content { height:1fr; }
    PendingInbox #pending-list { width:56%; min-width:45; }
    PendingInbox #pending-detail {
        width:1fr; padding:0 1; background:$surface; border:round $primary;
    }
    PendingInbox #pending-description { height:auto; }
    PendingInbox #pending-actions { height:1; }
    """

    def __init__(
        self,
        entries: dict[int, AuditRequest],
        store: PendingReviewStore,
        history: History,
        proposal_source: Path,
        output: Path,
    ):
        super().__init__()
        self.entries = entries
        self.store = store
        self.history = history
        self.proposal_source = proposal_source
        self.output = output
        self.resolutions = store.load()
        self.base: set[str] = set()
        self.read_base()
        self.reasons = sorted({entry.reason for entry in entries.values()})
        saved = history.preference(VIEW_PREFERENCE)
        self.saved = saved if isinstance(saved, dict) else {}
        reason = self.saved.get("reason")
        state = self.saved.get("state")
        self.reason = reason if reason in self.reasons else ""
        self.state = state if isinstance(state, str) and state in STATE_FILTERS else "all"
        self.visible_rows: list[int] = []

    def compose(self) -> ComposeResult:
        yield Static("Solicitudes pendientes · Auditoría", id="pending-heading")
        yield Input(placeholder="Buscar canción o artista · Esc limpia", id="pending-search")
        with Horizontal(id="pending-filters"):
            yield Select(
                [("Todos los motivos", "")] + [(reason, reason) for reason in self.reasons],
                value=self.reason,
                allow_blank=False,
                id="pending-reason",
            )
            yield Select(
                [(label, state) for state, label in STATE_FILTERS.items()],
                value=self.state,
                allow_blank=False,
                id="pending-state",
            )
        yield Static(id="pending-count")
        with Horizontal(id="pending-content"):
            yield DataTable(id="pending-list", cursor_type="row", zebra_stripes=True)
            with VerticalScroll(id="pending-detail"):
                yield Static(id="pending-description")
        yield Static(
            "/ Buscar  F Sin revisar  I Identificar  L En lista  X Descartar  S Aplazar",
            id="pending-keys",
        )
        with Horizontal(id="pending-actions"):
            yield Button("Volver · Esc", id="pending-back")
            yield Button("Resolver · Intro", id="pending-resolve")
            yield Button("C Referencias", id="pending-copy")
            yield Button("E Exportar", id="pending-export")

    def on_mount(self) -> None:
        self.table = self.query_one("#pending-list", DataTable)
        self.table.add_column("Canción / artista", width=24)
        self.table.add_column("Estado", width=14)
        self.refresh_table(self.saved.get("row"))
        self.table.focus()

    def read_base(self):
        try:
            songs = songs_from_json(self.proposal_source)
            self.base = {rule_key(a, t) for a, titles in songs.items() for t in titles}
            self.base_available = True
        except (OSError, ValueError):
            self.base_available = False
            self.base = set()

    def proposed(self, exclude=None):
        return {
            rule_key(*r.identified_track(self.entries[n]))
            for n, r in self.resolutions.items()
            if n != exclude and n in self.entries and r.status == "identified"
        }

    def action_search(self):
        search = self.query_one("#pending-search", Input)
        search.display = True
        search.focus()

    @on(Input.Changed, "#pending-search")
    def search_changed(self, event):
        event.stop()
        self.refresh_table(self.selected())

    @on(Input.Submitted, "#pending-search")
    def search_done(self, event):
        event.stop()
        self.table.focus()

    def action_pending(self):
        select = self.query_one("#pending-state", Select)
        select.value = "all" if self.state == "pending" else "pending"
        self.table.focus()

    def action_export(self):
        self.query_one("#pending-export", Button).press()

    def action_copy_links(self):
        number = self.selected()
        if number is not None and self.entries[number].references:
            self.app.copy_to_clipboard("\n".join(self.entries[number].references))
            self.notify("Referencias enviadas al portapapeles de la terminal")

    @on(Button.Pressed, "#pending-copy")
    def copy_links(self, event):
        event.stop()
        self.action_copy_links()

    def status_of(self, number: int) -> str:
        return self.resolutions.get(number, Resolution()).status

    def matches_filters(self, entry: AuditRequest, status: str) -> bool:
        if self.reason and entry.reason != self.reason:
            return False
        if self.state == "resolved":
            return status not in ("pending", "deferred")
        return self.state == "all" or self.state == status

    def refresh_table(self, keep: int | None, fallback: int = 0) -> None:
        self.visible_rows = []
        self.table.clear()
        query = normalize_title(self.query_one("#pending-search", Input).value)
        resolved = deferred = 0
        for number, entry in self.entries.items():
            status = self.status_of(number)
            resolved += status not in ("pending", "deferred")
            deferred += status == "deferred"
            if self.matches_filters(entry, status) and (
                not query or query in normalize_title(f"{entry.song} {entry.artist}")
            ):
                self.visible_rows.append(number)
                title = Text(no_wrap=True, overflow="ellipsis")
                title.append(entry.song + "\n", style="bold").append(entry.artist, style="dim")
                self.table.add_row(title, RESOLUTIONS[status], key=str(number), height=2)
        count = self.query_one("#pending-count", Static)
        ready = len(self.proposed() - self.base) if self.base_available else "?"
        self.query_one("#pending-export", Button).label = f"E Exportar ({ready})"
        count.update(
            f"{len(self.visible_rows)} de {len(self.entries)} · "
            f"{resolved} resueltas · {deferred} aplazadas"
        )
        if self.visible_rows:
            index = (
                self.visible_rows.index(keep)
                if keep in self.visible_rows
                else min(fallback, len(self.visible_rows) - 1)
            )
            self.table.move_cursor(row=index, animate=False)
        self.show_detail()

    def selected(self) -> int | None:
        index = self.table.cursor_row
        return self.visible_rows[index] if 0 <= index < len(self.visible_rows) else None

    def show_detail(self) -> None:
        number = self.selected()
        self.query_one("#pending-resolve", Button).disabled = number is None
        self.query_one("#pending-copy", Button).disabled = (
            number is None or not self.entries[number].references
        )
        detail = self.query_one("#pending-description", Static)
        if number is None:
            detail.update("No hay canciones con estos filtros.")
            self.remember(None)
            return
        entry = self.entries[number]
        resolution = self.resolutions.get(number, Resolution())
        text = Text()
        text.append(f"{entry.song}\n{entry.artist}\n\n", style="bold")
        text.append(f"Fila {number} · {RESOLUTIONS[resolution.status]}\n")
        if resolution.status == "identified":
            artist, song = resolution.identified_track(entry)
            if (artist, song) != (entry.artist, entry.song):
                text.append(f"Propuesta · {song} · {artist}\n")
        if resolution.note:
            text.append(f"{resolution.note}\n")
        text.append(f"\n{entry.reason}\n", style="bold")
        text.append(entry.detail)
        if entry.credits:
            text.append(f"\n\nOtros créditos sin confirmar\n{entry.credits}")
        if entry.references:
            text.append("\n\nReferencias de la auditoría\n" + "\n".join(entry.references))
        detail.update(text)
        self.query_one("#pending-detail", VerticalScroll).scroll_home(animate=False)
        self.remember(number)

    def remember(self, number: int | None) -> None:
        view = {"reason": self.reason, "state": self.state, "row": number}
        if view != self.saved:
            self.history.preference(VIEW_PREFERENCE, view)
            self.saved = view

    @on(Select.Changed, "#pending-filters Select")
    def filter_changed(self, event: Select.Changed) -> None:
        event.stop()
        reason = str(self.query_one("#pending-reason", Select).value)
        state = str(self.query_one("#pending-state", Select).value)
        if (reason, state) != (self.reason, self.state):
            self.reason, self.state = reason, state
            self.refresh_table(self.selected())

    @on(DataTable.RowHighlighted, "#pending-list")
    def highlight(self, event: DataTable.RowHighlighted) -> None:
        event.stop()
        self.show_detail()

    @on(DataTable.RowSelected, "#pending-list")
    @on(Button.Pressed, "#pending-resolve")
    def edit(self, event: DataTable.RowSelected | Button.Pressed) -> None:
        event.stop()
        self.action_resolve()

    def action_resolve(self, status=None):
        number = self.selected()
        if number is None:
            return

        def saved(resolution: Resolution | None) -> None:
            if resolution is None:
                return
            self.resolutions[number] = resolution
            index = self.table.cursor_row
            following = self.visible_rows[index + 1 : index + 2]
            keep = following[0] if editor.advance and following else number
            self.refresh_table(keep, fallback=index)
            self.table.focus()

        self.read_base()
        editor = ResolutionEditor(
            self.entries[number],
            self.resolutions.get(number, Resolution()),
            self.store,
            status=status,
            existing=self.base | self.proposed(number),
        )
        self.app.push_screen(editor, saved)

    @on(Button.Pressed, "#pending-back")
    def back_button(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_back()

    @on(Button.Pressed, "#pending-export")
    def preview_proposal(self, event: Button.Pressed) -> None:
        event.stop()
        try:
            proposal = prepare_song_proposal(self.proposal_source, self.entries, self.store.load())
        except (OSError, ValueError, sqlite3.Error) as exc:
            self.notify(str(exc), title="Vista previa no disponible", severity="warning", timeout=8)
            return
        self.app.push_screen(ProposalPreview(proposal, self.output))

    def action_back(self) -> None:
        search = self.query_one("#pending-search", Input)
        if search.display:
            search.value = ""
            search.display = False
            self.table.focus()
        else:
            self.dismiss(None)
