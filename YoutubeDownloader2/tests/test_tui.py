"""Exercise the real Textual driver headlessly. No media or network is required."""

from __future__ import annotations

import asyncio
import json
import threading
from unittest.mock import Mock

import pytest

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.review import _duration_of
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_detail import details, label
from ytdl_core.cli.tui_events import TerminalEvents, plain
from ytdl_core.cli.tui_session import History, feedback, library, run_batch
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.result import DownloadResult
from ytdl_core.state import load_state, save_state

PAIR = ("Marcos Witt", "De Gloria En Gloria")
SONGS = {PAIR[0]: [PAIR[1]]}


def make_args(folder, *options):
    return parse_args(["--data", json.dumps(SONGS), "--output", str(folder), "--tui", *options])


async def finish(app, pilot):
    for _ in range(30):
        if not app.running:
            return
        await pilot.pause(0.06)
    pytest.fail("El lote sigue activo")


@pytest.mark.parametrize("option", ["--select", "--interactive", "--quiet", "--repair"])
def test_incompatible_prompts(option, tmp_path):
    with pytest.raises(SystemExit):
        make_args(tmp_path, option)


def test_single_song_publishes_actual_result(tmp_path, monkeypatch):
    events = TerminalEvents()
    dl = MusicDownloader(events=events)

    def select(job):
        job.result.status = "skipped"
        job.result.reason = "ya existe"
        return False

    monkeypatch.setattr(dl, "_stage_select", select)
    (result,) = dl.download_batch(SONGS, tmp_path)
    assert result.status == "skipped" and result.reason == "ya existe"
    events.stop()
    assert dl.download_batch(SONGS, tmp_path) == []
    assert dl.download_batch({"A": ["x", "y"]}, tmp_path) == []
    assert dl.verify_library(SONGS, tmp_path) == []


def test_progress_is_coalesced_and_history_is_local(tmp_path):
    events = TerminalEvents()
    for i in range(101):
        events.on_download_progress(*PAIR, i, i * 10, 0, 0)
    assert events.take_progress() == {PAIR: (100, 1000)}
    assert not events.take_progress()
    db = History(tmp_path)
    db.save(
        [
            (
                PAIR,
                "Prueba",
                {
                    "status": "verified",
                    "url": "https://example.org/key",
                    "decision_probability": 0.75,
                },
                [{"id": "https://example.org/secret"}],
            )
        ]
    )
    db.close()
    db = History(tmp_path)
    data = db.detail(db.recent()[0][0])
    assert data["decision_probability"] == 0.75
    assert "secret" not in str(data) and "url" not in data
    db.close()


@pytest.mark.parametrize(
    "reason, expected",
    [
        (
            "Decider: rejected on conflicting_releases; no valid heuristic candidate; review required",
            "Sin elección",
        ),
        ("Kev evaluation failed: HTTP Error 403", "Error de IA"),
        ("This video is DRM protected", "DRM"),
        ("disk full", "Fallida"),
    ],
)
def test_failure_labels(reason, expected):
    assert label({"status": "failed", "reason": reason}) == expected
    assert label({"status": "downloaded", "reason": reason}) == "Descargada"


def test_denied_after_selection_is_visible_and_searchable(tmp_path):
    sink = TerminalEvents()
    reason = "DownloadError: \x1b[0;31mERROR: \x1b[0m unable to download video data: HTTP Error 403: Forbidden"
    assert plain(reason).startswith("DownloadError: ERROR: unable")

    def producer(*args, **kw):
        result = DownloadResult(*PAIR, reason=reason, final_candidate_id="E_ryat31qT8")
        sink.on_result(result)
        return [result]

    async def scenario():
        app = Dashboard(make_args(tmp_path), Config(), SONGS, sink, Mock(download_batch=producer))
        async with app.run_test(size=(132, 38)) as pilot:
            await finish(app, pilot)
            assert app.queue[PAIR]["status"] == "failed"
            assert app.cell(PAIR, "state").plain == "HTTP 403"
            assert "1 HTTP 403" in app.home.query_one("#summary").content.plain
            assert "falló la descarga" in app.content.content.plain
            assert "31m" not in app.content.content.plain
            app.search_text = "403"
            app.filter_index = 3
            assert app.visible(PAIR)
            saved = app.history.detail(app.history.recent()[0][0])
            assert "reason" not in saved and label(saved) == "HTTP 403"

    asyncio.run(scenario())


def test_download_status_is_independent_of_recording_alerts(tmp_path):
    artist = PAIR[0]
    plain_pair, alert_pair, failed_pair = ((artist, name) for name in ("Normal", "Dudosa", "Fallida"))
    songs = {artist: [pair[1] for pair in (plain_pair, alert_pair, failed_pair)]}
    sink = TerminalEvents()
    results = [
        DownloadResult(*plain_pair, status="downloaded", fingerprint_label="disabled"),
        DownloadResult(*alert_pair, status="downloaded", decision_needs_review=True, fingerprint_label="disabled"),
        DownloadResult(*failed_pair, status="failed", decision_needs_review=True, reason="No candidate"),
    ]

    def producer(*args, **kwargs):
        for result in results:
            sink.on_result(result)
        return results

    async def scenario():
        app = Dashboard(make_args(tmp_path), Config(), songs, sink, Mock(download_batch=producer))
        async with app.run_test(size=(132, 38)) as pilot:
            await finish(app, pilot)
            summary = app.home.query_one("#summary").content.plain
            assert "2 guardadas" in summary and "1 fallo" in summary and "1 con alertas" in summary
            assert app.cell(plain_pair, "state").plain == "Descargada"
            alert_cell = app.cell(alert_pair, "state").plain
            assert "Descargada" in alert_cell and "⚠" in alert_cell
            app.filter_index = 2
            assert [pair for pair in app.queue if app.visible(pair)] == [alert_pair]
            app.filter_index = 3
            assert [pair for pair in app.queue if app.visible(pair)] == [failed_pair]

            normal = details(plain_pair, app.queue[plain_pair], [], 0, [], "cyan").plain
            assert "Grabación sin confirmación independiente" in normal
            assert "Huella acústica" in normal and "Desactivada" in normal
            alert = details(alert_pair, app.queue[alert_pair], [], 0, [], "cyan").plain
            assert "Descargada" in alert and "Grabación con alerta" in alert
            assert label({"status": "verified", "fingerprint_label": "disabled"}) == "Comprobada"
            assert label({"status": "verified", "human_verified": True}) == "Verificada"

            await pilot.resize_terminal(95, 38)
            await pilot.pause()
            summary = app.home.query_one("#summary").content
            assert "2 guardadas" in summary.plain and "1 con alertas" in summary.plain
            assert summary.cell_len <= 95

    asyncio.run(scenario())


def test_review_distinguishes_missing_files_from_recording_alerts(tmp_path):
    artist = PAIR[0]
    folder = tmp_path / artist
    folder.mkdir()
    songs = {artist: ["Opcional", "Dudosa", "Ausente"]}
    records = {}
    for i, title in enumerate(songs[artist]):
        path = folder / f"{title}.mp3"
        if title != "Ausente":
            path.touch()
        records[f"{artist}::{title}"] = {
            "status": "downloaded",
            "source": "youtube",
            "source_title": title,
            "final_candidate_id": f"test-id-{i:03d}",
            "file_path": str(path),
            "fingerprint_label": "disabled",
            "decision_needs_review": title == "Dudosa",
        }
    config = Config()
    save_state({"downloads": records}, tmp_path, config.STATE_FILE)

    async def scenario():
        app = Dashboard(make_args(tmp_path, "--review"), config, songs, TerminalEvents(), Mock())
        async with app.run_test(size=(132, 38)):
            summary = app.home.query_one("#summary").content.plain
            assert "2 con alertas" in summary and "1 sin confirmar (opcional)" in summary
            assert app.keys[-1] == (artist, "Opcional")
            assert app.cell((artist, "Ausente"), "state").plain == "Sin archivo"
            assert "⚠" in app.cell((artist, "Dudosa"), "state").plain
            assert app.cell((artist, "Opcional"), "state").plain == "Descargada"
            missing_detail = app.content.content.plain
            assert "El archivo registrado ya no está disponible" in missing_detail
            assert "Grabación con alerta" not in missing_detail

    asyncio.run(scenario())


def test_simulation_navigation_and_history(monkeypatch, tmp_path):
    def fake_search(artist, song, *args, **kw):
        if song != PAIR[1]:
            return []
        return [
            {
                "id": "E_ryat31qT8",
                "title": "De Gloria en Gloria",
                "channel": "Marcos Witt",
                "_source": "youtube",
                "duration": 234,
            },
            {
                "id": "0O2XfbxNIPc",
                "title": "De Glória em Glória (De Gloria en Gloria)",
                "channel": "Marcos Witt",
                "_source": "youtube",
                "duration": 234,
            },
        ]

    monkeypatch.setattr("ytdl_core.cli.dry_run.search_all_sources", fake_search)

    async def scenario():
        app = Dashboard(
            make_args(tmp_path, "--dry-run"),
            Config(),
            {PAIR[0]: [PAIR[1], "Árbol", "Árbol"]},
            TerminalEvents(),
            None,
        )
        async with app.run_test(size=(124, 38)) as pilot:
            await finish(app, pilot)
            assert app.selected() == PAIR and len(app.keys) == 2
            assert app.queue[PAIR]["final_candidate_id"] == "E_ryat31qT8"
            assert "E_ryat31qT8" in app.content.content.plain
            await pilot.press("]")
            assert app.choice == 1
            await pilot.press("/", "a", "r", "b", "o", "l", "enter")
            assert app.keys == [(PAIR[0], "Árbol")]
            assert app.queue[app.selected()]["status"] == "unmatched"
            await pilot.press("escape", "4")
            assert len(app.keys) == 2
            await pilot.click("#tab5")
            await pilot.press("t")
            assert app.view == 5 and app.theme == "textual-light"
            await pilot.press("1", "ctrl+p")
            assert app.screen is not app.home
            await pilot.press("escape")
            await pilot.resize_terminal(80, 24)
            await pilot.pause(0.2)
            assert not app.inspector.display
            await pilot.press("enter")
            assert app.expanded and app.inspector.display
            await pilot.press("escape", "?", "escape")
            assert app.screen is app.home and not app.expanded

    asyncio.run(scenario())
    assert not (tmp_path / Config().STATE_FILE).exists()


def prepare_review(folder):
    config = Config()
    config.SELECTION_RULES_PATH = str(folder / "rules.json")
    path = folder / "local.mp3"
    path.write_bytes(b"preserve")
    row = {
        "file_path": str(path),
        "status": "downloaded",
        "source": "youtube",
        "final_candidate_id": "E_ryat31qT8",
        "source_title": "Gloria [red]",
    }
    save_state({"downloads": {"::".join(PAIR): row}}, folder, config.STATE_FILE)
    return config, path


def test_review_confirmation_and_audio(monkeypatch, tmp_path):
    config, path = prepare_review(tmp_path)
    player = Mock()
    player.poll.return_value = None
    play = Mock(return_value=player)
    monkeypatch.setattr("ytdl_core.cli.tui._play_clip", play)

    async def scenario():
        app = Dashboard(
            make_args(tmp_path, "--review", "--active-review"),
            config,
            SONGS,
            TerminalEvents(),
            None,
        )
        async with app.run_test(size=(100, 30)) as pilot:
            assert app.view == 2 and app.selected() == PAIR
            assert "Gloria [red]" in app.content.content.plain
            await pilot.press("l", "l", "a", "escape")
            play.assert_called_once()
            player.kill.assert_called_once()
            assert not (tmp_path / "rules.json").exists()
            await pilot.press("x")
            await pilot.click("#yes")
            await pilot.pause()
            assert app.records[PAIR]["decision_needs_review"]
            await pilot.press("a")
            await pilot.click("#yes")
            await pilot.pause()
            assert not app.pending
            assert app.records[PAIR]["human_verified"]
            await pilot.press("4")
            assert len(app.keys) == 2

    asyncio.run(scenario())
    rules = json.loads((tmp_path / "rules.json").read_text(encoding="utf8"))
    record = next(iter(rules.values()))
    assert [h["accepted"] for h in record["history"]] == [False, True]
    assert path.read_bytes() == b"preserve"


def test_stale_review_is_blocked(tmp_path):
    config, _ = prepare_review(tmp_path)
    args = make_args(tmp_path, "--review")
    _, pending = library(args, config, SONGS)
    state = load_state(tmp_path, config.STATE_FILE)
    state["downloads"]["::".join(PAIR)]["final_candidate_id"] = "different"
    save_state(state, tmp_path, config.STATE_FILE)
    with pytest.raises(ValueError):
        feedback(args, config, pending[PAIR], True)
    assert not (tmp_path / "rules.json").exists()


def test_replaced_audio_is_blocked_even_when_state_did_not_change(tmp_path):
    config, path = prepare_review(tmp_path)
    args = make_args(tmp_path, "--review")
    _, pending = library(args, config, SONGS)
    path.write_bytes(b"replaced audio")
    with pytest.raises(ValueError):
        feedback(args, config, pending[PAIR], True)
    assert not (tmp_path / "rules.json").exists()


def test_cancel_and_retry_do_not_truncate_json(tmp_path):
    args = make_args(tmp_path, "--update-json")
    args.file = tmp_path / "songs.json"
    songs = {"Artist": ["A", "B"]}
    args.file.write_text(json.dumps(songs), encoding="utf8")
    first = DownloadResult("Artist", "A", status="verified")
    second = DownloadResult("Artist", "B", status="failed")
    dl = Mock()
    dl.download_batch.return_value = [first]
    cancelled = TerminalEvents()
    cancelled.stop()
    run_batch(args, Config(), dl, cancelled, songs)
    assert json.loads(args.file.read_text(encoding="utf8")) == songs
    events = TerminalEvents()
    dl.download_batch.return_value = [first, second]
    run_batch(args, Config(), dl, events, songs)
    second.status = "downloaded"
    dl.download_batch.return_value = [second]
    run_batch(args, Config(), dl, events, {"Artist": ["B"]}, True)
    data = json.loads(args.file.read_text(encoding="utf8"))
    assert data["Artist"]["A"]["status"] == "verified"
    assert data["Artist"]["B"]["status"] == "downloaded"


def test_verify_real_files_and_reports(tmp_path):
    import wave

    folder = tmp_path / "Artista"
    folder.mkdir()
    with wave.open(str(folder / "Audio.wav"), "wb") as audio:
        audio.setparams((1, 2, 44100, 0, "NONE", "NONE"))
        audio.writeframes(b"\x00\x01" * 44100 * 4)
    assert _duration_of(folder / "Audio.wav") == 4
    args = make_args(tmp_path, "--verify", "--report", "json")
    args.format = "wav"
    config = Config()
    events = TerminalEvents()
    dl = MusicDownloader(config=config, events=events)

    async def scenario():
        app = Dashboard(args, config, {"Artista": ["Audio", "Ausente"]}, events, dl)
        async with app.run_test() as pilot:
            await finish(app, pilot)
            assert not app.failure
            assert app.queue["Artista", "Audio"]["status"] == "verified"
            assert app.queue["Artista", "Ausente"]["status"] == "failed"
            assert len(app.past) == 2

    asyncio.run(scenario())
    assert json.loads((tmp_path / "missing_songs.json").read_text(encoding="utf8")) == {
        "Artista": ["Ausente"]
    }


def test_pause_and_clean_shutdown(tmp_path):
    events = TerminalEvents()
    go = threading.Event()

    def run(songs, **kw):
        go.wait(4)
        if events.admit_song(*PAIR):
            raise AssertionError("Work admitted during shutdown")
        return []

    dl = Mock(download_batch=run)

    async def scenario():
        app = Dashboard(make_args(tmp_path), Config(), SONGS, events, dl)
        async with app.run_test() as pilot:
            await pilot.press("p")
            go.set()
            await pilot.pause(0.15)
            assert not events.ready.is_set() and app.running
            await pilot.press("q", "escape")
            assert not events.stopped.is_set()
            await pilot.press("ctrl+q")
            await pilot.click("#yes")
            await finish(app, pilot)
            assert events.stopped.is_set() and not events.published

    asyncio.run(scenario())


def test_retry_only_failed_song(tmp_path):
    events = TerminalEvents()

    def run(songs, **kw):
        events.on_session_start(1)
        result = DownloadResult(*PAIR, status="skipped" if kw["skip_existing"] else "failed")
        events.on_result(result)
        return [result]

    dl = Mock(download_batch=Mock(side_effect=run))

    async def scenario():
        app = Dashboard(make_args(tmp_path), Config(), SONGS, events, dl)
        async with app.run_test() as pilot:
            await finish(app, pilot)
            assert app.queue[PAIR]["status"] == "failed"
            await pilot.press("r")
            await pilot.click("#yes")
            await finish(app, pilot)
            assert app.queue[PAIR]["status"] == "skipped"
            assert dl.download_batch.call_count == 2

    asyncio.run(scenario())
