"""Recover explicit recording choices without changing download state."""

import asyncio
import json
from unittest.mock import Mock

import pytest

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.review_status import prior_choice, recording_alert
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_events import TerminalEvents
from ytdl_core.cli.tui_session import History, library
from ytdl_core.config import Config
from ytdl_core.matching import rule_key
from ytdl_core.result import DownloadResult
from ytdl_core.state import load_state, save_state

PAIR = ("Artista", "Canción")
KEY = rule_key(*PAIR)
SONGS = {PAIR[0]: [PAIR[1]]}
MEDIA = "youtube:abcdefghijk"


def saved_song(folder):
    path = folder / "local.mp3"
    path.touch()
    return dict(
        status="downloaded",
        source="ytmusic_api",
        final_candidate_id="abcdefghijk",
        file_path=str(path),
        decision_needs_review=True,
        decision_failed_gates=["title"],
    )


@pytest.mark.parametrize("origin", ["rules", "history", "feedback", "reviewed_media"])
def test_previous_selection_survives_reprocessing_and_skip(tmp_path, origin):
    cfg = Config()
    cfg.SELECTION_RULES_PATH = str(tmp_path / "rules.json")
    if origin == "rules":
        cfg.SELECTION_RULES[KEY] = {"accept": [MEDIA]}
    elif origin == "feedback":
        cfg.SELECTION_RULES[KEY] = {"history": [{"media": MEDIA, "accepted": True}]}
    elif origin == "history":
        history = History(tmp_path)
        chosen = dict(
            status="verified",
            human_verified=True,
            source="youtube",
            final_candidate_id="abcdefghijk",
        )
        history.save([(PAIR, "Selección", chosen, [])])
        history.save([(PAIR, "Descarga", {"status": "skipped"}, [])] * 2001)
        history.close()
    state = {"downloads": {"::".join(PAIR): saved_song(tmp_path)}}
    if origin == "reviewed_media":
        state["downloads"]["::".join(PAIR)]["reviewed_media"] = MEDIA
    save_state(state, tmp_path)
    args = parse_args(
        ["--tui", "--data", json.dumps(SONGS), "--skip-existing", "--output", str(tmp_path)]
    )
    sink = TerminalEvents()

    def run(*args, **kwargs):
        result = DownloadResult(*PAIR, status="skipped", file_path=tmp_path / "local.mp3")
        sink.on_result(result)
        return [result]

    async def scenario():
        app = Dashboard(args, cfg, SONGS, sink, Mock(download_batch=run))
        async with app.run_test(size=(120, 36)) as pilot:
            for _ in range(30):
                if not app.running:
                    break
                await pilot.pause(0.05)
            assert not app.running and not app.failure
            assert PAIR not in app.pending
            assert app.cell(PAIR, "library").plain == "Tu elección"
            assert app.cell(PAIR, "state").plain == "Omitida"
            assert "Ya elegiste esta grabación" in app.content.content.plain
            assert "revisión pendiente" not in app.content.content.plain
            assert "0 con alertas" in app.query_one("#summary").content.plain
            await pilot.press("3", "c")
            assert app.screen.query_one("#paneA").border_subtitle == "Tu elección anterior"
            assert app.screen.old == state["downloads"]["::".join(PAIR)]

    asyncio.run(scenario())
    assert load_state(tmp_path) == state
    assert not (tmp_path / "rules.json").exists()


def test_previous_choice_requires_exact_recording_and_respects_rejections(tmp_path):
    row = saved_song(tmp_path)
    history = {KEY: MEDIA}
    assert prior_choice(row, PAIR, {}, history)
    assert not prior_choice(row, ("Otro", PAIR[1]), {}, history)
    assert not prior_choice(dict(row, source="soundcloud"), PAIR, {}, history)
    assert not prior_choice(dict(row, human_verified=False), PAIR, {}, history)
    assert not prior_choice(dict(row, final_candidate_id="other"), PAIR, {}, history)
    assert not prior_choice(dict(row, reviewed_media="youtube:other"), PAIR, {}, history)
    assert not prior_choice(row, PAIR, {KEY: {"reject": [MEDIA]}}, history)
    assert not prior_choice(row, PAIR, {KEY: {"youtube_id": "another_id"}}, history)
    assert not prior_choice(
        row,
        PAIR,
        {
            KEY: {
                "history": [
                    {"media": MEDIA, "accepted": True},
                    {"media": MEDIA, "accepted": False},
                ]
            }
        },
        history,
    )


def test_manual_choice_keeps_duplicate_alert_and_original_feedback_snapshot(tmp_path):
    cfg = Config()
    cfg.SELECTION_RULES[KEY] = {"accept": [MEDIA]}
    row = saved_song(tmp_path)
    save_state({"downloads": {"::".join(PAIR): row, "Otro::Tema": row}}, tmp_path)
    args = parse_args(["review", "--tui", "--output", str(tmp_path)])
    records, pending = library(args, cfg, SONGS)
    assert pending[PAIR]["entry"] == row
    assert pending[PAIR]["audit"]["codes"] == ["duplicate_media"]
    assert recording_alert(records[PAIR], pending[PAIR]["audit"])


def test_history_ignores_automatic_verification_and_undo(tmp_path):
    history = History(tmp_path)
    try:
        row = dict(status="verified", source="youtube", final_candidate_id="abcdefghijk")
        history.save([(PAIR, "Verificación", row, [])])
        assert not history.manual_choices()
        history.save([(PAIR, "Aceptación", dict(row, human_verified=True), [])])
        assert history.manual_choices() == {KEY: MEDIA}
        history.save([(PAIR, "Deshacer", row, [])])
        assert not history.manual_choices()
    finally:
        history.close()
