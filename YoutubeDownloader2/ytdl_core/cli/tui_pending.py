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
    BINDINGS = [("escape", "cancel", "Volver")]
    DEFAULT_CSS = """
    ResolutionEditor { align:center middle; background:$background 70%; }
    ResolutionEditor #resolution-form {
        width:72; max-width:96%; height:auto; padding:1 2; background:$surface;
        border:round $accent;
    }
    ResolutionEditor #resolution-title, ResolutionEditor #resolution-error { height:auto; }
    ResolutionEditor #resolution-error { color:$error; }
    ResolutionEditor Horizontal { height:1; margin-top:1; }
    ResolutionEditor #resolution-track { height:4; margin-top:0; }
    ResolutionEditor #resolution-track Vertical { width:1fr; }
    ResolutionEditor #resolution-track Static { height:1; }
    """

    def __init__(self, entry: AuditRequest, current: Resolution, store: PendingReviewStore):
        super().__init__()
        self.entry = entry
        self.current = current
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
                value=self.current.status,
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
            yield Static(id="resolution-error")
            with Horizontal():
                yield Button("Volver · Esc", id="resolution-cancel")
                yield Button("Guardar", id="resolution-save", variant="success")

    def on_mount(self) -> None:
        self.query_one("#resolution-track").display = self.current.status == "identified"

    @on(Select.Changed, "#resolution-status")
    def status_changed(self, event: Select.Changed) -> None:
        event.stop()
        self.query_one("#resolution-track").display = event.value == "identified"

    @on(Input.Changed)
    def input_changed(self, event: Input.Changed) -> None:
        event.stop()

    def action_cancel(self) -> None:
        self.dismiss(None)

    @on(Button.Pressed, "#resolution-cancel")
    def cancel_button(self, event: Button.Pressed) -> None:
        event.stop()
        self.action_cancel()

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
        resolution = Resolution(status, note, artist, song) if status != "pending" else Resolution()
        try:
            self.store.save(self.entry.number, resolution)
        except sqlite3.Error as exc:
            error.update(Text(f"No se pudo guardar la resolución · {exc}"))
            return
        self.dismiss(resolution)


class ProposalPreview(ModalScreen[None]):
    BINDINGS = [("escape", "back", "Volver")]
    DEFAULT_CSS = """
    ProposalPreview { background:$background; padding:0 1; }
    ProposalPreview #proposal-heading { height:1; color:$accent; text-style:bold; }
    ProposalPreview TabbedContent, ProposalPreview TabPane, ProposalPreview VerticalScroll {
        height:1fr;
    }
    ProposalPreview VerticalScroll { padding:0 1; background:$surface; }
    ProposalPreview Horizontal { height:1; }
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
                "Confirmar exportación",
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
    BINDINGS = [("escape", "back", "Volver")]
    DEFAULT_CSS = """
    PendingInbox { background:$background; padding:0 1; }
    PendingInbox #pending-heading { height:1; color:$accent; text-style:bold; }
    PendingInbox #pending-filters { height:3; }
    PendingInbox #pending-reason { width:2fr; }
    PendingInbox #pending-state { width:1fr; }
    PendingInbox #pending-count { height:1; color:$text-muted; }
    PendingInbox #pending-content { height:1fr; }
    PendingInbox #pending-list { width:56%; }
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
        self.reasons = sorted({entry.reason for entry in entries.values()})
        saved = history.preference(VIEW_PREFERENCE)
        self.saved = saved if isinstance(saved, dict) else {}
        reason = self.saved.get("reason")
        state = self.saved.get("state")
        self.reason = reason if reason in self.reasons else ""
        self.state = state if isinstance(state, str) and state in STATE_FILTERS else "all"
        self.visible_rows: list[int] = []

    def compose(self) -> ComposeResult:
        yield Static("Pendientes de la auditoría", id="pending-heading")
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
        with Horizontal(id="pending-actions"):
            yield Button("Volver · Esc", id="pending-back")
            yield Button("Resolver · Intro", id="pending-resolve")
            yield Button("Exportar propuesta", id="pending-export")

    def on_mount(self) -> None:
        self.table = self.query_one("#pending-list", DataTable)
        self.table.add_column("Canción / artista", width=25)
        self.table.add_column("Estado", width=14)
        self.refresh_table(self.saved.get("row"))
        self.table.focus()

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
        resolved = deferred = 0
        for number, entry in self.entries.items():
            status = self.status_of(number)
            resolved += status not in ("pending", "deferred")
            deferred += status == "deferred"
            if self.matches_filters(entry, status):
                self.visible_rows.append(number)
                title = Text(no_wrap=True, overflow="ellipsis")
                title.append(entry.song + "\n", style="bold").append(entry.artist, style="dim")
                self.table.add_row(title, RESOLUTIONS[status], key=str(number), height=2)
        count = self.query_one("#pending-count", Static)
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
        number = self.selected()
        if number is None:
            return

        def saved(resolution: Resolution | None) -> None:
            if resolution is None:
                return
            self.resolutions[number] = resolution
            self.refresh_table(number, fallback=self.table.cursor_row)
            self.table.focus()

        self.app.push_screen(
            ResolutionEditor(
                self.entries[number], self.resolutions.get(number, Resolution()), self.store
            ),
            saved,
        )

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
        self.dismiss(None)
