import asyncio
import json
from collections import Counter
from unittest.mock import Mock

import pytest
from textual.widgets import Button, Input, Select, Static, TabbedContent

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.inputs import read_song_list
from ytdl_core.cli.pending_export import (
    ProposalDuplicate,
    export_song_proposal,
    prepare_song_proposal,
)
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_events import TerminalEvents
from ytdl_core.cli.tui_pending import PendingInbox, ProposalPreview, ResolutionEditor
from ytdl_core.config import Config
from ytdl_core.pending_review import Resolution, load_pending_audit


def test_reserve_list_contains_original_audit_rows():
    entries = load_pending_audit()
    assert len(entries) == 181
    assert Counter(entry.reason for entry in entries.values()) == {
        "Edición confirmada sin selección segura": 1,
        "Posible título de álbum": 27,
        "Sin identificación concluyente": 119,
        "Título compartido con otro artista": 34,
    }
    assert entries[255].song == "Cuán Grande"
    assert entries[255].references


def test_dashboard_inbox_saves_resolution_filters_and_row(tmp_path):
    source = tmp_path / "song.json"
    original = b'{"Artista confirmado": ["Pista previa"]}\n'
    source.write_bytes(original)
    output = tmp_path / "biblioteca"

    def dashboard():
        args = parse_args(["review", str(source), "--output", str(output), "--tui"])
        return Dashboard(args, Config(), {}, TerminalEvents(), Mock())

    asyncio.run(review_and_reopen(dashboard, output))
    assert source.read_bytes() == original


async def review_and_reopen(dashboard, output):
    app = dashboard()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.click("#pending-tab")
        inbox = app.screen
        assert isinstance(inbox, PendingInbox)
        assert inbox.table.row_count == 181

        await pilot.click("#pending-reason")
        await pilot.press("home", "down", "down", "enter")
        assert inbox.query_one("#pending-reason", Select).value == "Posible título de álbum"
        assert inbox.table.row_count == 27
        inbox.table.focus()
        await pilot.press("down", "enter")
        number = inbox.selected()
        editor = app.screen
        assert isinstance(editor, ResolutionEditor)
        editor.query_one("#resolution-status", Select).value = "identified"
        await pilot.pause()
        await pilot.click("#resolution-save")
        assert app.screen is editor
        assert "Indica qué pista" in editor.query_one("#resolution-error", Static).content

        editor.query_one("#resolution-artist", Input).value = "Artista confirmado"
        editor.query_one("#resolution-song", Input).value = "Título corregido"
        editor.query_one("#resolution-note", Input).value = "Pista encontrada en otra edición"
        await pilot.press("enter")
        assert app.screen is inbox
        assert inbox.resolutions[number] == Resolution(
            "identified",
            "Pista encontrada en otra edición",
            "Artista confirmado",
            "Título corregido",
        )
        another_reason = next(row for row in inbox.entries.values() if row.reason != inbox.reason)
        inbox.store.save(
            another_reason.number,
            Resolution("identified", "Coincide", "Artista confirmado", "pista previa"),
        )
        assert not app.queue

    app = dashboard()
    async with app.run_test(size=(80, 24)) as pilot:
        await pilot.press("6")
        inbox = app.screen
        assert isinstance(inbox, PendingInbox)
        assert inbox.table.row_count == 27
        assert inbox.selected() == number
        assert "Pista encontrada" in inbox.query_one("#pending-description", Static).content.plain

        inbox.query_one("#pending-state", Select).value = "pending"
        await pilot.pause()
        assert number not in inbox.visible_rows
        await pilot.click("#pending-export")
        preview = app.screen
        assert isinstance(preview, ProposalPreview)
        added_list = preview.query_one("#proposal-added-list", Static)
        assert added_list.region.height > 0
        assert "Título corregido · Artista confirmado" in added_list.content.plain
        tabs = preview.query_one(TabbedContent)
        await pilot.click(tabs.get_tab("proposal-duplicates"))
        assert tabs.active == "proposal-duplicates"
        duplicate_list = preview.query_one("#proposal-duplicate-list", Static)
        assert duplicate_list.region.height > 0
        assert (
            "pista previa · Artista confirmado\n  Ya en song.json" in duplicate_list.content.plain
        )
        assert not list(output.glob("song.propuesta-*.json"))
        await pilot.press("escape")
        assert app.screen is inbox
        assert not list(output.glob("song.propuesta-*.json"))

        await pilot.press("e")
        assert isinstance(app.screen, ProposalPreview)
        await pilot.press("enter")
        assert app.screen is inbox
        (proposal,) = output.glob("song.propuesta-*.json")
        songs, _ = read_song_list(proposal)
        assert songs == {"Artista confirmado": ["Pista previa", "Título corregido"]}

        inbox.query_one("#pending-state", Select).value = "resolved"
        await pilot.pause()
        assert inbox.table.row_count == 1
        await pilot.click("#pending-resolve")
        editor = app.screen
        assert isinstance(editor, ResolutionEditor)
        editor.query_one("#resolution-status", Select).value = "pending"
        await pilot.pause()
        await pilot.click("#resolution-save")
        assert inbox.table.row_count == 0
        await pilot.click("#pending-export")
        preview = app.screen
        assert isinstance(preview, ProposalPreview)
        assert preview.query_one(TabbedContent).active == "proposal-duplicates"
        assert preview.query_one("#proposal-confirm", Button).disabled
        await pilot.press("enter")
        assert app.screen is preview
        await pilot.press("escape")
        await pilot.press("escape")
        assert app.screen is app.home


def test_proposal_merges_unique_identifications_and_preserves_playlist_formats(tmp_path):
    base = tmp_path / "song.json"
    original = {
        "José": {"Otra canción": {"status": "verified", "album": "En vivo"}},
        "Abel": [{"title": "Luz", "edition": "Estudio"}],
    }
    base.write_text(json.dumps(original, ensure_ascii=False), encoding="utf-8")
    entries = load_pending_audit()
    first, second, third, fourth, fifth, sixth = list(entries)[:6]
    resolutions = {
        first: Resolution("identified", "Confirmada", "jose", "Una canción"),
        second: Resolution("identified", "Repetida", "José", "Una Cancion"),
        third: Resolution("identified", "Ya estaba", "Abel", "luz"),
        fourth: Resolution("linked", "Ya en la lista"),
        fifth: Resolution("deferred", "Más tarde"),
        sixth: Resolution("identified", "Guardada antes de permitir correcciones"),
    }
    plan = prepare_song_proposal(base, entries, resolutions)
    assert plan.additions == (("José", "Una canción"), (entries[sixth].artist, entries[sixth].song))
    assert plan.duplicates == (
        ProposalDuplicate("José", "Una Cancion", in_base=False),
        ProposalDuplicate("Abel", "luz", in_base=True),
    )
    path = export_song_proposal(plan, tmp_path)
    assert json.loads(base.read_text(encoding="utf-8")) == original
    proposal = json.loads(path.read_text(encoding="utf-8"))
    assert proposal["José"] == {**original["José"], "Una canción": {"status": "pending"}}
    assert proposal["Abel"] == original["Abel"]
    assert proposal[entries[sixth].artist] == [entries[sixth].song]
    read_song_list(path)


def test_preview_cannot_export_after_the_base_changes(tmp_path):
    base = tmp_path / "song.json"
    base.write_text("{}", encoding="utf-8")
    entries = load_pending_audit()
    plan = prepare_song_proposal(base, entries, {next(iter(entries)): Resolution("identified")})
    base.write_text('{"Artista": ["Pista nueva"]}', encoding="utf-8")

    with pytest.raises(ValueError, match="La lista base cambió"):
        export_song_proposal(plan, tmp_path)

    assert list(tmp_path.iterdir()) == [base]
