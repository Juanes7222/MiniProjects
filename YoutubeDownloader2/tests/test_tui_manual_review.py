"""Offline review sessions with the real Textual pilot."""

import asyncio
import json
import sqlite3
import threading
from contextlib import closing, contextmanager
from unittest.mock import Mock

import pytest

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_compare import Compare
from ytdl_core.cli.tui_events import TerminalEvents
from ytdl_core.cli.tui_session import History
from ytdl_core.cli.tui_start import Launcher
from ytdl_core.config import Config
from ytdl_core.result import DownloadResult
from ytdl_core.retry_queue import record_retry_queue
from ytdl_core.state import load_state, save_state

ARTIST = "Grupo"
TITLES = ["Alerta", "Fallida", "Cola", "Normal", "Elegida", "Verificada", "Ausente", "Nueva"]
SONGS = {ARTIST: TITLES}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "song.json").write_text(json.dumps(SONGS), encoding="utf8")
    records = {}
    for i, title in enumerate(TITLES):
        if title in ("Cola", "Nueva"):
            continue
        path = tmp_path / (title + ".mp3")
        if title not in ("Ausente", "Fallida"):
            path.write_bytes(b"mock")
        row = dict(
            status="downloaded",
            file_path=str(path),
            source="youtube",
            source_title=title,
            final_candidate_id=str(i).zfill(11),
        )
        if title == "Fallida":
            row = dict(
                status="failed", reason="HTTP Error 403: Forbidden", decision_needs_review=True
            )
        if title == "Alerta":
            row["decision_needs_review"] = True
        if title == "Elegida":
            row.update(human_verified=True, status="verified")
        if title == "Verificada":
            row.update(fingerprint_verified=True, status="verified")
        records[f"{ARTIST}::{title}"] = row
    save_state({"downloads": records}, tmp_path)
    record_retry_queue(
        tmp_path,
        [
            DownloadResult(ARTIST, title, status="failed", reason="No valid result")
            for title in ("Cola", "Fuera")
        ],
    )
    return tmp_path


def open_session(folder, scope="partial", *, all_library=False):
    source = [] if all_library else ["song.json"]
    args = parse_args(
        ["review", *source, "--tui", "--review-scope", scope, "--output", str(folder)]
    )
    config = Config()
    config.SELECTION_RULES_PATH = str(folder / "rules.json")
    return Dashboard(args, config, {} if all_library else SONGS, TerminalEvents(), None)


def titles(app):
    return [k[1] for k in app.keys]


async def wait_for(pilot, condition):
    for _ in range(60):
        if condition():
            return
        await pilot.pause(0.05)
    pytest.fail("La operación no terminó")


def pending_changes(folder):
    with closing(sqlite3.connect(folder / ".ytdl-history.sqlite3")) as db:
        return db.execute(
            "SELECT song,token,payload FROM review_downloads ORDER BY rowid"
        ).fetchall()


def test_unwritable_queue_keeps_the_selection_open(folder, monkeypatch):
    install = Mock()
    monkeypatch.setattr("ytdl_core.cli.tui_compare.install_choice", install)

    async def run():
        app = open_session(folder)
        pair = (ARTIST, "Alerta")
        app.choices[pair] = [dict(id="abcdefghijk", title="Otra", source="youtube")]
        async with app.run_test() as pilot:
            await pilot.press("down", "c", "b")
            app.history.db.execute("PRAGMA query_only=ON")
            try:
                await pilot.press("r", "enter")
                assert isinstance(app.screen, Compare)
                assert "No se pudo guardar" in str(app.screen.query_one("#notice").content)
                assert not install.called and not app.review.downloads
                assert app.selected() == pair
            finally:
                app.history.db.execute("PRAGMA query_only=OFF")

    asyncio.run(run())


def test_review_pause_and_automatic_restart_in_order(folder, monkeypatch):
    first, second = (ARTIST, "Alerta"), (ARTIST, "Fallida")
    release = threading.Event()
    calls = []

    @contextmanager
    def stage(args, config, pair, row, target):
        calls.append((pair, row["id"], args.format, args.quality))
        if len(calls) == 1:
            assert args.review_stop.wait(10)
        else:
            assert release.wait(10)
        path = folder / (pair[1] + ".staged")
        path.write_bytes(b"verified")
        yield (
            DownloadResult(*pair, status="verified"),
            path,
            dict(
                status="verified",
                human_verified=True,
                source="youtube",
                file_path=str(target),
                final_candidate_id=row["id"],
            ),
        )

    monkeypatch.setattr("ytdl_core.cli.manual.stage_choice", stage)

    async def run():
        app = open_session(folder)
        app.args.format, app.args.quality = "opus", "256"
        app.choices[first] = [
            dict(
                id="abcdefghijk",
                title="Otra",
                source="youtube",
                url="https://example.invalid/?token=secret",
                cookies="private",
            )
        ]
        app.choices[second] = [dict(id="ABCDEFGHIJK", title="Segunda", source="youtube")]
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("down", "c", "b", "r", "enter", "c", "a", "r", "enter")
            saved = pending_changes(folder)
            assert [s for s, _, _ in saved] == ["Alerta", "Fallida"]
            assert "secret" not in str(saved) and "private" not in str(saved)
            other = History(folder)
            assert not other.claim_changes()
            other.close()
            await pilot.press("q", "p")
            assert app.review_stop.is_set()
        assert (folder / "Alerta.mp3").read_bytes() == b"mock"
        assert len(pending_changes(folder)) == 2
        resumed = open_session(folder)
        async with resumed.run_test() as pilot:
            try:
                await wait_for(pilot, lambda: len(calls) == 2)
                assert list(resumed.review.downloads) == [first, second]
                assert resumed.selected() == (ARTIST, "Cola")
                assert first not in resumed.keys and second not in resumed.keys
            finally:
                release.set()
            await wait_for(pilot, lambda: not resumed.review.downloads)
            assert not resumed.review.errors
            assert resumed.review_done == {first: "Reemplazo", second: "Selección"}
            assert not pending_changes(folder)
        again = open_session(folder)
        async with again.run_test():
            assert not again.review.downloads and again.review_done == resumed.review_done
        assert calls == [(first, "abcdefghijk", "opus", "256")] * 2 + [
            (second, "ABCDEFGHIJK", "opus", "256")
        ]

    asyncio.run(run())


@pytest.mark.parametrize("case", ["changed", "installed", "other_list", "batch", "mixed"])
def test_recovery_after_interruption(folder, monkeypatch, case):
    from ytdl_core.cli.manual import file_version
    from ytdl_core.cli.tui_compare import ReviewDownload

    pair = ARTIST, "Alerta"
    state = load_state(folder)
    old = state["downloads"]["Grupo::Alerta"]
    row = dict(id="abcdefghijk", title="Otra", source="youtube")
    app = open_session(folder)
    job = ReviewDownload(
        pair,
        row,
        old,
        file_version(folder / "Alerta.mp3"),
        [row],
        "unique",
        "mp3",
        "192",
        app.review.key,
        True,
    )
    app.history.reserve_change(job, job.payload())
    app.history.db.execute("UPDATE review_downloads SET pid=123456")
    app.history.db.commit()
    app.history.close()
    app.monitor.close()
    monkeypatch.setattr("psutil.pid_exists", lambda pid: False)
    if case == "changed":
        (folder / "Alerta.mp3").write_bytes(b"changed externally")
    if case == "installed":
        old.update(
            human_verified=True,
            status="verified",
            final_candidate_id=row["id"],
            review_download_id=job.token,
            decision_needs_review=False,
        )
        save_state(state, folder)

    def install(args, config, requested, selected, original, version):
        assert requested == pair and selected["id"] == row["id"]
        old.update(
            human_verified=True,
            status="verified",
            final_candidate_id=row["id"],
            review_download_id=job.token,
            decision_needs_review=False,
        )
        save_state(state, folder)
        return old, folder / "backup", []

    recorded = Mock(side_effect=install)
    monkeypatch.setattr("ytdl_core.cli.tui_compare.install_choice", recorded)

    async def run():
        preview = open_session(folder)
        preview.args.dry_run = True
        async with preview.run_test():
            assert not preview.review.downloads and not recorded.called
            assert len(pending_changes(folder)) == 1
        resumed = open_session(folder)
        if case == "other_list":
            resumed.songs = {ARTIST: ["Normal"]}
            resumed.review.key = "review:" + "a" * 64
        if case in ("batch", "mixed"):
            resumed.args.review = False
            resumed.mode = "Descarga"
            resumed.view = 1
            resumed.songs = {ARTIST: ["Alerta"]}
            resumed.queue = {pair: {}}
            if case == "mixed":
                resumed.songs[ARTIST].append("Normal")
                resumed.queue[ARTIST, "Normal"] = {}

                def run_batch(songs, **kwargs):
                    assert not recorded.called
                    result = DownloadResult(ARTIST, "Normal", status="skipped")
                    resumed.sink.on_result(result)
                    return [result]

                resumed.dl = Mock(download_batch=Mock(side_effect=run_batch))
        async with resumed.run_test() as pilot:
            await wait_for(pilot, lambda: not resumed.review.downloads)
            if case == "mixed":
                assert not resumed.failure
                assert resumed.dl.download_batch.call_args.args[0] == {ARTIST: ["Normal"]}
            assert not pending_changes(folder)
            if case == "changed":
                assert pair in resumed.review.errors and pair in resumed.keys
                assert (folder / "Alerta.mp3").read_bytes() == b"changed externally"
            else:
                assert not resumed.review.errors
                if case == "other_list":
                    assert pair not in resumed.review.scope_keys()
                else:
                    assert resumed.review_done[pair] == "Reemplazo"
        assert recorded.call_count == int(case in ("other_list", "batch", "mixed"))
        again = open_session(folder)
        async with again.run_test():
            assert not again.review.downloads
            if case != "changed":
                assert again.review_done[pair] == "Reemplazo"
            assert not again.history.unfinished()

    asyncio.run(run())


def test_background_replacements_allow_votes_and_keep_the_next_comparison(folder, monkeypatch):
    started, release = threading.Event(), threading.Event()
    calls = []
    first = (ARTIST, "Alerta")
    second = (ARTIST, "Fallida")
    chosen = dict(id="abcdefghijk", title="Otra edición", source="youtube")

    @contextmanager
    def stage(args, config, pair, row, target):
        calls.append(pair)
        started.set()
        assert release.wait(15)
        staged = folder / (pair[1] + ".staged")
        staged.write_bytes(b"new version")
        result = DownloadResult(*pair, status="verified")
        entry = dict(
            status="verified",
            file_path=str(target),
            human_verified=True,
            source="youtube",
            final_candidate_id=row["id"],
        )
        yield result, staged, entry

    monkeypatch.setattr("ytdl_core.cli.manual.stage_choice", stage)

    async def run():
        app = open_session(folder, "full")
        app.choices[first] = [chosen]
        app.choices[second] = [dict(chosen, id="ABCDEFGHIJK")]
        app.choices[ARTIST, "Elegida"] = [dict(chosen, id="01234567891")]
        async with app.run_test(size=(112, 34)) as pilot:
            try:
                await pilot.press("down", "c", "b", "r", "enter")
                await wait_for(pilot, started.is_set)
                assert app.screen is app.home and app.selected() == second
                assert first in app.review.downloads and first not in app.review_done
                assert (folder / "Alerta.mp3").read_bytes() == b"mock"
                assert "0/8" in app.query_one("#progress").content.plain
                await pilot.press("c", "a", "r", "enter")
                assert list(app.review.downloads) == [first, second]
                assert app.selected() == (ARTIST, "Cola")
                await pilot.press("j")
                assert app.cell(first, "state").plain == "Descargando"
                assert app.cell(second, "state").plain == "En cola"
                await pilot.press("a", "c", "n", "s")
                assert app.screen is app.home and not app.review_done and not app.deferred
                await pilot.press("j")
                assert app.selected() == (ARTIST, "Cola")
                app.table.move_cursor(row=app.positions[ARTIST, "Normal"])
                await pilot.press("v", "a")
                assert app.review_done[ARTIST, "Normal"] == "Aceptada"
                assert calls == [first]
                assert app.selected() == (ARTIST, "Elegida")
                await pilot.press("c")
                comparison = app.screen
                assert isinstance(comparison, Compare)
                release.set()
                await wait_for(pilot, lambda: not app.review.downloads)
                assert app.screen is comparison and app.selected() == (ARTIST, "Elegida")
                await pilot.press("escape")
                assert app.review_done[first] == "Reemplazo"
                assert app.review_done[second] == "Selección"
                assert "3/8" in app.query_one("#progress").content.plain
                assert calls == [first, second] and not app.review.errors
            finally:
                release.set()

    asyncio.run(run())
    saved = load_state(folder)["downloads"]
    for title in ("Alerta", "Fallida", "Normal"):
        assert saved[f"Grupo::{title}"]["human_verified"]
    assert (folder / "Alerta.mp3").read_bytes() == b"new version"
    assert next((folder / ".ytdl-backups").glob("*/Alerta.mp3")).read_bytes() == b"mock"


@pytest.mark.parametrize("confirm_first", [True, False])
def test_failed_background_change_returns_without_stealing_selection(
    folder, monkeypatch, confirm_first
):
    release = threading.Event()
    original = load_state(folder)
    pair = ARTIST, "Alerta"

    def fail(*args):
        assert release.wait(15)
        raise ValueError("HTTP Error 403: Forbidden https://example.invalid/?token=secret")

    monkeypatch.setattr("ytdl_core.cli.tui_compare.install_choice", fail)

    async def run():
        app = open_session(folder)
        app.choices[pair] = [dict(id="abcdefghijk", title="Otra", source="youtube")]
        async with app.run_test(size=(80, 24)) as pilot:
            try:
                await pilot.press("down", "c", "b", "r", "enter")
                assert app.selected() == (ARTIST, "Fallida")
                await pilot.press("q", "escape")
                assert not app.closing and app.review.downloads
                await pilot.press("q")
                if confirm_first:
                    await pilot.press("enter")
                    assert app.closing
                release.set()
                await wait_for(pilot, lambda: not app.review.downloads)
                if not confirm_first:
                    await pilot.press("enter")
                assert not app.closing and app.selected() == (ARTIST, "Fallida")
                assert pair in app.keys and pair not in app.review_done
                assert app.review.errors[pair] == "HTTP 403"
                await pilot.press("j")
                assert app.selected() == pair
                assert "Falló cambio" in app.cell(pair, "state").plain
                assert "secret" not in app.content.content.plain
                await pilot.press("3", "j")
                assert app.view == 2 and app.selected() == pair
                await pilot.press("c")
                assert (
                    isinstance(app.screen, Compare) and app.screen.option(1)["id"] == "abcdefghijk"
                )
                release.clear()
                await pilot.press("b", "r", "enter")
                assert pair in app.review.downloads and pair not in app.review.errors
                assert app.selected() == (ARTIST, "Fallida")
                release.set()
                await wait_for(pilot, lambda: not app.review.downloads)
            finally:
                release.set()

    asyncio.run(run())
    assert load_state(folder) == original
    assert (folder / "Alerta.mp3").read_bytes() == b"mock"


def test_launcher_scope_and_keyboard_switch(folder):
    async def run():
        launcher = Launcher()
        async with launcher.run_test(size=(80, 24)) as pilot:
            assert launcher.query_one("#review-scope").value == "partial"
            launcher.query_one("#review-scope").value = "full"
            launcher.query_one("#folder").value = str(folder)
            await pilot.press("ctrl+enter")
        assert launcher.return_value.review_scope == "full"
        app = open_session(folder)
        async with app.run_test(size=(80, 24)) as pilot:
            assert titles(app) == ["Ausente", "Alerta", "Fallida", "Cola"]
            assert "0/4" in app.query_one("#progress").content.plain
            await pilot.press("e")
            assert titles(app) == ["Fallida", "Cola"]
            await pilot.press("b")
            assert set(titles(app)) == set(TITLES)
            assert app.cell((ARTIST, "Elegida"), "state").plain == "Tu elección"
            assert app.cell((ARTIST, "Verificada"), "state").plain == "Verificada"
            assert app.table.max_scroll_x == 0
            await pilot.click("#partial")
            await pilot.press("f")
            assert titles(app) == ["Ausente", "Alerta"]
        app = open_session(folder, all_library=True)
        async with app.run_test():
            assert "Fuera" in titles(app)
            assert "Nueva" not in titles(app)

    asyncio.run(run())


def test_progress_resumes_and_changed_files_return(folder):
    original = load_state(folder)

    async def run():
        app = open_session(folder)
        async with app.run_test() as pilot:
            await pilot.press("s", "n")
            assert app.selected() == (ARTIST, "Fallida")
            assert "1/4" in app.query_one("#progress").content.plain
            await pilot.press("u")
            assert app.selected() == (ARTIST, "Alerta")
            await pilot.press("n", "n")
        app = open_session(folder)
        async with app.run_test() as pilot:
            assert titles(app) == ["Cola", "Ausente"]
            assert "2/4" in app.query_one("#progress").content.plain
            await pilot.press("d")
            assert set(titles(app)) == {"Alerta", "Fallida"}
            await pilot.press("s")
            assert app.selected() == (ARTIST, "Alerta") and app.review_filter == 0
            await pilot.press("n")
            (folder / "Alerta.mp3").write_bytes(b"new content")
            await pilot.press("f5")
            assert "Alerta" in titles(app)
            await pilot.press("ctrl+r", "escape")
            assert app.review_done
            await pilot.press("ctrl+r", "enter")
            assert len(app.keys) == 4 and not app.deferred and not app.review_done

    asyncio.run(run())
    assert original == load_state(folder)
    assert not (folder / "rules.json").exists()


@pytest.mark.parametrize("close_pending", [False, True])
def test_retry_only_compare_cancel_and_confirm_advances(folder, monkeypatch, close_pending):
    pair = (ARTIST, "Cola")
    release = threading.Event()
    picked = dict(id="abcdefghijk", title="Cola", source="youtube")

    def install(args, config, request, row, old, version):
        assert request == pair and old == {} and version is None
        assert release.wait(15)
        target = folder / "Cola.mp3"
        target.touch()
        entry = dict(
            status="verified",
            human_verified=True,
            source="youtube",
            file_path=str(target),
            final_candidate_id=row["id"],
        )
        state = load_state(folder)
        state["downloads"]["Grupo::Cola"] = entry
        save_state(state, folder)
        return entry, None, []

    recorded = Mock(side_effect=install)
    monkeypatch.setattr("ytdl_core.cli.tui_compare.install_choice", recorded)

    async def run():
        app = open_session(folder)
        app.choices[pair] = [picked]
        async with app.run_test(size=(120, 34)) as pilot:
            await pilot.press("down", "down", "down", "c")
            assert isinstance(app.screen, Compare) and app.screen.direct
            await pilot.press("escape")
            assert app.selected() == pair and not app.review_done and not recorded.called
            try:
                await pilot.press("a", "a", "r", "enter")
                if close_pending:
                    exit_app = Mock()
                    monkeypatch.setattr(app, "exit", exit_app)
                    await pilot.press("q", "enter")
                    assert app.closing and not exit_app.called
            finally:
                release.set()
            await wait_for(pilot, lambda: not app.review.downloads)
            assert app.screen is app.home
            assert app.selected() == (ARTIST, "Ausente")
            assert app.review_done[pair] == "Selección"
            if close_pending:
                exit_app.assert_called_once()
            else:
                assert "1/4" in app.query_one("#progress").content.plain
            assert recorded.call_count == 1

    asyncio.run(run())


def test_autoplay_follows_arrows_without_playing_failed_items(folder, monkeypatch):
    def player(*args):
        proc = Mock()
        proc.poll.return_value = None
        return proc

    play = Mock(side_effect=player)
    monkeypatch.setattr("ytdl_core.cli.tui._play_clip", play)

    async def run():
        app = open_session(folder)
        async with app.run_test() as pilot:
            await pilot.press("down", "o")
            first = app.player
            assert play.call_count == 1
            await pilot.press("down")
            await pilot.pause(0.25)
            assert app.playing is None and play.call_count == 1
            first.kill.assert_called_once()
            await pilot.press("up")
            await pilot.pause(0.25)
            assert app.playing == (ARTIST, "Alerta") and play.call_count == 2

    asyncio.run(run())


def test_saved_decision_and_cursor_survive_reopen_and_reset(folder):
    async def run():
        first = open_session(folder)
        async with first.run_test(size=(112, 30)) as pilot:
            await pilot.press("down", "v", "a")
            assert first.review_done[ARTIST, "Alerta"] == "Aceptada"
            assert first.selected() == (ARTIST, "Fallida")
            await pilot.press("down")
            assert first.selected() == (ARTIST, "Cola")
        saved = load_state(folder)
        assert saved["downloads"]["Grupo::Alerta"]["human_verified"]
        rules = (folder / "rules.json").read_bytes()

        resumed = open_session(folder)
        async with resumed.run_test(size=(112, 30)) as pilot:
            assert resumed.selected() == (ARTIST, "Cola")
            assert not resumed.fast and not resumed.autoplay
            assert "Alerta" not in titles(resumed)
            assert "1/4" in resumed.query_one("#progress").content.plain
            await pilot.press("b")
            assert "1/8" in resumed.query_one("#progress").content.plain
            await pilot.press("ctrl+r", "enter")
            assert "Alerta" in titles(resumed)
            assert resumed.cell((ARTIST, "Alerta"), "state").plain == "Tu elección"
            await pilot.press("b")
            assert "Alerta" not in titles(resumed)
        assert load_state(folder) == saved
        assert (folder / "rules.json").read_bytes() == rules

    asyncio.run(run())
