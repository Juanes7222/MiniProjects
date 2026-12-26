import asyncio
import json
import threading
from unittest.mock import Mock

import pytest
from textual.widgets import Input, Select

from ytdl_core.cli import manual
from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_compare import Compare, decisions
from ytdl_core.cli.tui_events import TerminalEvents, snapshot
from ytdl_core.cli.tui_session import History
from ytdl_core.cli.tui_start import Launcher
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.result import DownloadResult
from ytdl_core.state import save_state, load_state

PAIR = ("Marcos Witt", "De Gloria En Gloria")
KEY = "::".join(PAIR)
SONGS = {PAIR[0]: [PAIR[1]]}
ROW = dict(
    id="E_ryat31qT8",
    source="ytmusic_api",
    channel="Marcos Witt",
    duration=234,
    title="De Gloria en Gloria",
    score=255,
)
OTHER = dict(ROW, id="4iUEq3VOHos", title="Otra edición")


def test_provider_crash_keeps_candidates_for_manual_selection(tmp_path, monkeypatch):
    events = TerminalEvents()
    dl = MusicDownloader(events=events, musicbrainz=False)
    dl.decision_classifier = Mock()
    dl.decision_classifier.select.side_effect = RuntimeError("provider offline")
    ranked = [(dict(r, _source="youtube"), r["score"], {}) for r in (OTHER, ROW)]
    monkeypatch.setattr("ytdl_core.core.search_all_sources", lambda *a, **kw: [ROW])
    monkeypatch.setattr("ytdl_core.core.select_best_result", lambda *a, **kw: (None, ranked))
    with pytest.raises(RuntimeError, match="provider offline"):
        dl._search_and_select(
            *PAIR,
            tmp_path,
            {},
            threading.Lock(),
            KEY,
            DownloadResult(*PAIR),
            threading.Event(),
            None,
        )
    choices = []
    while not events.messages.empty():
        kind, _, (_, value) = events.messages.get_nowait()
        if kind == "candidates":
            choices = value
    assert [x["id"] for x in choices] == [OTHER["id"], ROW["id"]]


@pytest.mark.parametrize(
    "route",
    ["enter", "search", "late", "inspector", "button", "history", "prior", "library", "early"],
)
def test_live_failed_choice_runs_alongside_batch(tmp_path, monkeypatch, route):
    empty, late = route == "search", route == "late"
    args = parse_args(
        [
            "--tui",
            "--data",
            json.dumps(SONGS),
            "--output",
            str(tmp_path),
            "--skip-fingerprint",
            "--no-silence-check",
        ]
    )
    args.acoustid_key = None
    cfg = Config(STATE_FLUSH_INTERVAL=0.01, PERFORMANCE_HISTORY=False)
    cfg.SELECTION_RULES_PATH = str(tmp_path / "rules.json")
    sink = TerminalEvents()
    dl = MusicDownloader(config=cfg, events=sink, workers=2)
    songs = {PAIR[0]: [PAIR[1], "Automatic"]}
    if route == "prior":
        songs = {PAIR[0]: ["Automatic"]}
        history = History(tmp_path)
        history.save([(PAIR, "Descarga", {"status": "failed"}, [OTHER, ROW])])
        history.close()
    release = threading.Event()
    finish_selection = threading.Event()
    fetching = threading.Event()
    finish_choice = threading.Event()
    calls = []

    def select(job):
        if job.song == PAIR[1]:
            job.result.reason = (
                "No valid result" if empty else "Decider: no valid heuristic candidate"
            )
            if not empty:
                sink.on_candidates_scored(
                    *PAIR, [(dict(r, _source="youtube"), r["score"], {}) for r in (OTHER, ROW)]
                )
            if route == "early":
                finish_selection.wait(20)
            dl._save_result(
                job.state,
                job.state_lock,
                job.key,
                "failed",
                None,
                None,
                None,
                job.output_dir,
                result=job.result,
                writer=dl._state_writer,
            )
        else:
            release.wait(20)
            job.result.status = "skipped"
            dl._save_result(
                job.state,
                job.state_lock,
                job.key,
                "skipped",
                None,
                None,
                None,
                job.output_dir,
                result=job.result,
                writer=dl._state_writer,
            )
        return False

    def download(url, folder, *args):
        calls.append(url)
        fetching.set()
        finish_choice.wait(20)
        path = folder / "chosen.mp3"
        path.write_bytes(b"chosen audio")
        return path, ""

    monkeypatch.setattr(dl, "_prime_catalogs", lambda *a: None)
    monkeypatch.setattr(dl, "_stage_select", select)
    monkeypatch.setattr("ytdl_core.core.execute_download", download)
    monkeypatch.setattr("ytdl_core.core.embed_and_verify", lambda *a: True)
    monkeypatch.setattr("ytdl_core.core.check_duration", lambda *a: (True, 234, None))
    monkeypatch.setattr("ytdl_core.cli.tui_compare.more_candidates", lambda *a: [ROW])

    async def scenario():
        app = Dashboard(args, cfg, songs, sink, dl)
        async with app.run_test(size=(130, 38)) as pilot:
            try:
                await pilot.pause(0.35)
                assert app.running
                if route == "early":
                    await pilot.press("c", "b")
                    assert isinstance(app.screen, Compare) and app.screen.readonly
                    assert not calls
                    finish_selection.set()
                    await pilot.pause(0.3)
                if route == "prior":
                    assert PAIR not in app.queue
                else:
                    assert app.queue[PAIR]["status"] == "failed"
                if route == "library":
                    await pilot.press("3")
                elif route != "early":
                    await pilot.press("4" if route in ("history", "prior") else "e")
                if route in ("inspector", "prior"):
                    await pilot.press("right_square_bracket")
                    assert app.choice == 1
                else:
                    if route != "early":
                        await pilot.press("c")
                    assert isinstance(app.screen, Compare) and app.screen.direct
                    if empty:
                        await pilot.press("m", "enter")
                        await pilot.pause(0.25)
                    elif route not in ("button", "history"):
                        await pilot.press("down")
                    side = 1 if route in ("button", "history") else 0
                    assert app.screen.option(side)["id"] == ROW["id"]
                assert not calls
                if late:
                    release.set()
                    finish_choice.set()
                    for _ in range(40):
                        if not app.running:
                            break
                        await pilot.pause(0.05)
                    assert not app.running
                if route == "button":
                    await pilot.click("#pickB")
                else:
                    await pilot.press({"history": "b", "enter": "enter"}.get(route, "a"))
                assert isinstance(app.screen, Compare) and not calls
                if route == "inspector":
                    await pilot.press("ctrl+d")
                else:
                    await pilot.press("r")
                    assert not calls
                    await pilot.click("#yes")
                await pilot.pause(0.35)
                assert app.screen is app.home and app.running != late
                assert fetching.is_set(), app.queue[PAIR]
                assert calls == ["https://www.youtube.com/watch?v=E_ryat31qT8"]
                release.set()
                await pilot.pause(0.3)
                assert app.queue[(PAIR[0], "Automatic")]["status"] == "skipped"
                assert app.running != late
                finish_choice.set()
                for _ in range(40):
                    await pilot.pause(0.05)
                    if not app.running:
                        break
                assert not app.running
                assert app.queue[PAIR]["status"] == "verified", app.queue[PAIR]
                assert app.completed() == 2
                assert PAIR not in app.pending
                assert app.history.recent()[0][-2] == "Selección"
                if route == "history":
                    # The old attempt remains visible, but its recording is resolved.
                    assert app.item(app.selected())[1]["status"] == "failed"
                    await pilot.press("a", "c", "b", "r")
                    assert isinstance(app.screen, Compare) and app.screen.readonly
                    assert len(calls) == 1
                    await pilot.press("escape")
            finally:
                finish_selection.set()
                release.set()
                finish_choice.set()

    asyncio.run(scenario())
    state = load_state(tmp_path)["downloads"]
    assert state[KEY]["human_verified"] and state[KEY]["final_candidate_id"] == ROW["id"]
    assert state[PAIR[0] + "::Automatic"]["status"] == "skipped"
    assert (tmp_path / PAIR[0] / (PAIR[1] + ".mp3")).read_bytes() == b"chosen audio"
    assert json.loads((tmp_path / "rules.json").read_text("utf8"))[KEY]["youtube_id"] == ROW["id"]
    queue = tmp_path / "retry_queue.json"
    assert not queue.exists() or not json.loads(queue.read_text("utf8"))["items"]
    assert not list(tmp_path.glob(".ytdl-stage-*"))


def test_other_sources_only_rebuild_public_track_links():
    assert (
        manual.candidate_url(dict(source="soundcloud", id="123"))
        == "https://api.soundcloud.com/tracks/123"
    )
    page = "https://artist.bandcamp.com/track/name"
    items = snapshot(
        [(dict(id="987", _source="bandcamp", webpage_url=page + "?token=secret"), 99, {})]
    )
    assert manual.candidate_url(items[0]) == page
    assert "secret" not in json.dumps(items)
    for slugs in ("user@evil.test/song", "../../media", "host/name?token=secret"):
        with pytest.raises(ValueError):
            manual.candidate_url(dict(source="bandcamp", public_track=slugs))


def test_live_rejects_occupied_destination(tmp_path, monkeypatch):
    from ytdl_core.cli.live_choices import LiveChoices
    from ytdl_core.statewriter import CoalescingStateWriter

    args, config, old, original = setup_test(tmp_path, monkeypatch)
    sink = TerminalEvents()
    live = LiveChoices(args, config, sink)
    writer = CoalescingStateWriter({"downloads": {KEY: old}}, tmp_path)
    live.bind(writer, None, threading.Event())
    assert live.submit(PAIR, ROW)
    assert not live.close()
    assert not live.submit(PAIR, ROW)
    assert original.read_bytes() == b"old audio"
    assert writer.state["downloads"][KEY] == old
    assert not (tmp_path / "rules.json").exists()


def setup_test(folder, monkeypatch):
    args = parse_args(
        [
            "--tui",
            "--review",
            "--data",
            json.dumps(SONGS),
            "--output",
            str(folder),
            "--skip-fingerprint",
            "--no-silence-check",
        ]
    )
    args.acoustid_key = None
    config = Config()
    config.SELECTION_RULES_PATH = str(folder / "rules.json")
    original = folder / "Song.mp3"
    original.write_bytes(b"old audio")
    old = dict(
        status="downloaded",
        final_candidate_id="0O2XfbxNIPc",
        source_title="De Glória em Glória",
        source="youtube",
        file_path=str(original),
    )
    save_state({"downloads": {KEY: old}}, folder)

    def download(url, output_dir, *args):
        assert url == "https://www.youtube.com/watch?v=E_ryat31qT8"
        path = output_dir / "chosen.mp3"
        path.write_bytes(b"chosen audio")
        return path, None

    monkeypatch.setattr("ytdl_core.core.execute_download", download)
    monkeypatch.setattr("ytdl_core.core.embed_and_verify", lambda *a: True)
    monkeypatch.setattr("ytdl_core.core.check_duration", lambda *a: (True, 234, None))
    return args, config, old, original


def test_exact_choice_replaces_only_after_confirmation(tmp_path, monkeypatch):
    args, config, old, path = setup_test(tmp_path, monkeypatch)

    async def scenario():
        app = Dashboard(args, config, SONGS, TerminalEvents(), None)
        app.choices[PAIR] = [ROW, OTHER]
        async with app.run_test(size=(108, 31)) as p:
            await p.press("c")
            screen = app.screen
            assert isinstance(screen, Compare)
            assert screen.option(0)["local"] and screen.option(1) == ROW
            monkeypatch.setattr(
                "ytdl_core.cli.tui_compare.compare_clips",
                lambda *args: {"verdict": "insufficient"},
            )
            await p.press("h")
            await p.pause()
            assert "Evidencia insuficiente" in str(screen.query_one("#notice").content)
            assert screen.chosen is None and path.read_bytes() == b"old audio"
            await p.press("b", "right")
            assert screen.chosen is None and screen.option(1) == OTHER
            await p.press("left", "b", "r", "escape")
            assert path.read_bytes() == b"old audio"
            await p.press("r", "enter")
            for _ in range(25):
                await p.pause(0.05)
                if app.screen is app.home and not app.review.downloads:
                    break
            assert app.screen is app.home, screen.query_one("#notice").content
            assert not app.pending
            assert app.records[PAIR]["human_verified"]
            assert app.history.recent()[0][-2] == "Reemplazo"

    asyncio.run(scenario())
    assert path.read_bytes() == b"chosen audio"
    (backup,) = (tmp_path / ".ytdl-backups").glob("*/Song.mp3")
    assert backup.read_bytes() == b"old audio"
    assert json.loads((backup.parent / "registro.json").read_text(encoding="utf8"))[KEY] == old
    rule = json.loads((tmp_path / "rules.json").read_text(encoding="utf8"))[KEY]
    assert rule["youtube_id"] == ROW["id"] and rule["accept"] == ["youtube:" + ROW["id"]]
    assert not list(tmp_path.glob(".ytdl-stage-*"))


@pytest.mark.parametrize("failure", ["audio", "changed", "rules", "wrong_id", "verification"])
def test_failed_install_preserves_original(tmp_path, monkeypatch, failure):
    args, config, old, path = setup_test(tmp_path, monkeypatch)
    version = manual.file_version(path)
    if failure == "audio":
        monkeypatch.setattr("ytdl_core.core.execute_download", lambda *a: (None, "no audio"))
    elif failure == "rules":
        monkeypatch.setattr(manual, "save_feedback", Mock(side_effect=OSError("rules")))
    elif failure == "changed":
        path.write_bytes(b"edited")
    elif failure == "verification":
        monkeypatch.setattr("ytdl_core.core.check_duration", lambda *a: (False, 1, "excerpt"))
    else:
        real = manual.fetch_selected

        def wrong(*a):
            result = real(*a)
            result.final_candidate_id = "other"
            return result

        monkeypatch.setattr(manual, "fetch_selected", wrong)
    with pytest.raises((ValueError, OSError)):
        manual.install_choice(args, config, PAIR, ROW, old, version)
    assert path.read_bytes() == (b"edited" if failure == "changed" else b"old audio")
    assert load_state(tmp_path)["downloads"][KEY] == old
    assert not (tmp_path / "rules.json").exists()


def test_model_evidence_and_id_validation():
    row = dict(
        id=ROW["id"],
        _decision_dimensions={"song": 0.8, "artist.requested": 0.98, "artist.other": 0.02},
        _decision_prompts={"song": "Is the title a match?", "artist": "Who sings?"},
        _decision_comparison={"votes": ["B", "B"], "result": "B"},
        _decision_finalist="B",
    )
    text = decisions(snapshot([(row, 100, {})])[0]).plain
    assert "Who sings?" in text and "98.0%" in text and "B, B" in text
    for invalid in [dict(ROW, id="file:///test.mp3"), dict(ROW, source="soundcloud")]:
        with pytest.raises(ValueError):
            manual.youtube_url(invalid)


def test_keep_manual_choice_and_features_beyond_first_page(tmp_path, monkeypatch):
    args, config, old, path = setup_test(tmp_path, monkeypatch)
    selected = snapshot(
        [
            (
                dict(
                    ROW,
                    _source="youtube",
                    _main_title="de gloria en gloria",
                    _title_similarity=0.99,
                ),
                255,
                {},
            )
        ]
    )[0]
    h = History(tmp_path)
    h.save(
        [
            (
                PAIR,
                "Selección",
                {"status": "verified", "final_candidate_id": ROW["id"]},
                [{"id": str(i)} for i in range(25)] + [selected],
            )
        ]
    )
    choices = h.choices(PAIR)
    h.close()
    assert len(choices) == 20 and choices[-1] == selected
    manual.install_choice(args, config, PAIR, choices[-1], old, manual.file_version(path))
    rule = json.loads((tmp_path / "rules.json").read_text(encoding="utf8"))[KEY]
    assert rule["history"][0]["training"] == selected["training"]
    assert selected["training"]["media"] == "youtube:" + ROW["id"]


def test_manual_search_does_not_change_request_or_pin(tmp_path, monkeypatch):
    args, config, _, _ = setup_test(tmp_path, monkeypatch)
    config.SELECTION_RULES = {"marcos witt::de gloria en gloria": {"youtube_id": "0O2XfbxNIPc"}}
    search = Mock(return_value=[dict(ROW, webpage_url=manual.youtube_url(ROW))])
    monkeypatch.setattr(manual, "search_with_variants", search)
    found = manual.more_candidates(PAIR, args, config, "Marcos Witt Tú y Yo")
    assert search.call_args.kwargs["queries"] == ["Marcos Witt Tú y Yo"]
    assert search.call_args.args[:2] == PAIR
    assert found[0]["id"] == ROW["id"]
    assert config.SELECTION_RULES["marcos witt::de gloria en gloria"]["youtube_id"] == "0O2XfbxNIPc"


@pytest.mark.parametrize("mode", ["dry_run", "verify"])
def test_simulation_read_only(tmp_path, monkeypatch, mode):
    args, config, _, path = setup_test(tmp_path, monkeypatch)
    setattr(args, mode, True)

    async def check():
        app = Dashboard(args, config, SONGS, TerminalEvents(), None)
        app.choices[PAIR] = [ROW]
        async with app.run_test() as pilot:
            await pilot.press("c", "b", "r")
            assert isinstance(app.screen, Compare) and app.screen.readonly
            await pilot.press("escape")

    asyncio.run(check())
    assert path.read_bytes() == b"old audio"
    assert not (tmp_path / "rules.json").exists()


def test_stream_cancel_and_fresh_url(tmp_path, monkeypatch):
    args, _, _, _ = setup_test(tmp_path, monkeypatch)
    info = {"id": ROW["id"], "url": "https://example.test/current", "duration": 240}
    monkeypatch.setattr("yt_dlp.YoutubeDL.extract_info", lambda *a, **kw: info)
    monkeypatch.setattr(manual.shutil, "which", lambda key: key)
    popen = Mock()
    monkeypatch.setattr(manual.subprocess, "Popen", popen)
    cancel = threading.Event()
    cancel.set()
    assert manual.stream_clip(ROW, args, cancel) is None
    popen.assert_not_called()
    cancel.clear()
    manual.stream_clip(ROW, args, cancel)
    command = popen.call_args.args[0]
    assert command[-1] == info["url"] and "-nodisp" in command
    info["id"] = "different"
    with pytest.raises(ValueError):
        manual.stream_clip(ROW, args, cancel)


def test_search_preview_and_neither(tmp_path, monkeypatch):
    args, config, old, path = setup_test(tmp_path, monkeypatch)
    find = Mock(return_value=[ROW, OTHER, ROW])
    monkeypatch.setattr("ytdl_core.cli.tui_compare.more_candidates", find)
    sound = Mock()
    sound.poll.return_value = None
    stream = Mock(return_value=sound)
    monkeypatch.setattr("ytdl_core.cli.tui_compare.stream_clip", stream)

    async def scenario():
        app = Dashboard(args, config, SONGS, TerminalEvents(), None)
        async with app.run_test(size=(80, 24)) as p:
            await p.press("c", "a", "b", "c", "enter")
            await p.pause(0.25)
            assert find.call_args.args[-1] == "abc"
            assert len(app.screen.rows) == 3
            await p.press("2")
            await p.pause(0.15)
            assert stream.call_args.args[0] == ROW
            await p.press("space", "d", "n")
            sound.kill.assert_called_once()
            assert app.screen is app.home and app.choices[PAIR] == [ROW, OTHER]

    asyncio.run(scenario())
    assert path.read_bytes() == b"old audio" and not (tmp_path / "rules.json").exists()


def test_resume_only_remaining_and_persist_theme(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    h = History(tmp_path)
    h.begin([PAIR, ("A", "B")], "opus")
    h.save([(PAIR, "Descarga", dict(status="failed"), [ROW])])
    assert not h.unfinished()
    h.close()

    async def start():
        app = Launcher()
        async with app.run_test(size=(100, 31)) as p:
            app.query_one("#folder", Input).value = str(tmp_path)
            app.query_one("#mode", Select).value = "resume"
            await p.pause(0.1)
            await p.click("#start")
        return app.return_value

    args = asyncio.run(start())
    assert json.loads(args.data) == {"A": ["B"]} and args.format == "opus" and args.skip_existing
    h = History(tmp_path)
    assert h.choices(PAIR) == [ROW]
    h.begin([("A", "B")], "opus", args.resume_session)
    h.save([(("A", "B"), "Descarga", dict(status="downloaded"), [])])
    h.close()
    h = History(tmp_path)
    assert not h.unfinished()
    h.close()

    async def view():
        args = parse_args(["--tui", "--review", "--data", "{}", "--output", str(tmp_path)])
        ui = Dashboard(args, Config(), {}, TerminalEvents(), None)
        async with ui.run_test() as pilot:
            await pilot.press("m", "t", ">")
        ui = Dashboard(args, Config(), {}, TerminalEvents(), None)
        async with ui.run_test():
            assert ui.theme == "textual-light" and ui.simple and ui.panel_width == 45

    asyncio.run(view())
