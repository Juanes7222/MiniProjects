"""List policies and saved recording state in the offline Textual driver."""

import asyncio
import json
from unittest.mock import Mock

import pytest

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_batch import DownloadPlan
from ytdl_core.cli.tui_events import TerminalEvents
from ytdl_core.cli.tui_session import History
from ytdl_core.cli.tui_start import Launcher
from ytdl_core.config import Config
from ytdl_core.result import DownloadResult
from ytdl_core.retry_queue import load_retry_details, record_retry_queue
from ytdl_core.state import load_state, save_state

SONGS = {"A": ["Dudosa", "Fallida", "Protegida", "Nueva"]}


@pytest.fixture
def folder(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "song.json").write_text(json.dumps(SONGS), encoding="utf8")
    path = tmp_path / "record.mp3"
    path.touch()
    save_state(
        {
            "downloads": {
                "A::Dudosa": dict(
                    status="downloaded", file_path=str(path), decision_needs_review=True
                ),
                "A::Fallida": dict(status="failed", reason="HTTP Error 403: Forbidden"),
            }
        },
        tmp_path,
    )
    record_retry_queue(
        tmp_path,
        [
            DownloadResult("A", title, status="failed", reason="DRM protected")
            for title in ("Protegida", "Fuera de lista", "Dudosa")
        ],
    )
    return tmp_path


def test_plan_uses_list_scope_and_saved_success_over_stale_retry(folder):
    plan = DownloadPlan.preview(SONGS, folder, Config())
    assert plan.counts() == {"http_403": 1, "drm": 1}
    assert plan.select("retry") == SONGS
    assert plan.select("skip") == {"A": ["Dudosa", "Nueva"]}
    assert plan.select("only") == {"A": ["Fallida", "Protegida"]}
    assert plan.select("reasons", {"http_403"}) == {"A": ["Dudosa", "Fallida", "Nueva"]}


def test_launcher_reasons_with_keyboard(folder):
    async def scenario():
        app = Launcher()
        async with app.run_test(size=(80, 24)) as pilot:
            app.query_one("#folder").value = str(folder)
            app.query_one("#mode").value = "download"
            app.query_one("#failure-policy").value = "reasons"
            await pilot.pause(0.35)
            assert "2 fallidas previas" in str(app.query_one("#preview").content)
            await pilot.press("ctrl+enter")
            assert "al menos un motivo" in str(app.query_one("#info").content)
            app.query_one("#reasons").focus()
            await pilot.press("enter", "space", "down", "space", "enter")
            assert app.reasons == {"http_403", "drm"}
            assert "4 en lote" in str(app.query_one("#preview").content)
            app.query_one("#reasons").focus()
            await pilot.press("enter", "space", "escape")
            assert len(app.reasons) == 2
            await pilot.press("ctrl+enter")
        assert app.return_value.skip_existing
        assert app.return_value.failure_policy == "reasons"
        assert app.return_value.retry_reasons == {"http_403", "drm"}

    asyncio.run(scenario())


def test_launcher_resets_scope_when_changing_folder(folder):
    async def scenario():
        app = Launcher()
        async with app.run_test(size=(100, 32)) as pilot:
            app.query_one("#folder").value = str(folder)
            app.query_one("#mode").value = "download"
            app.query_one("#existing").value = "process"
            app.query_one("#failure-policy").value = "only"
            await pilot.pause(0.35)
            assert not app.query_one("#existing-options").display
            assert "2 en lote" in str(app.query_one("#preview").content)
            app.query_one("#folder").value = str(folder / "other")
            await pilot.pause(0.35)
            await pilot.press("ctrl+enter")
            assert "No hay fallos anteriores" in str(app.query_one("#info").content)
            app.query_one("#failure-policy").value = "skip"
            await pilot.pause()
            assert "4 en lote" in str(app.query_one("#preview").content)
            await pilot.press("ctrl+enter")
        assert app.return_value.failure_policy == "skip"
        assert not app.return_value.skip_existing

    asyncio.run(scenario())


def make_dashboard(folder, policy, sink, producer):
    args = parse_args(["--file", "song.json", "--output", str(folder), "--skip-existing", "--tui"])
    args.failure_policy = policy
    return Dashboard(args, Config(), SONGS, sink, Mock(download_batch=producer))


async def finish(app, pilot):
    for _ in range(40):
        if not app.running:
            assert not app.failure
            return
        await pilot.pause(0.05)
    pytest.fail("El lote sigue activo")


def test_omissions_preserve_alerts_and_failures(folder):
    initial = load_state(folder), load_retry_details(folder)
    sink = TerminalEvents()
    producer = Mock()

    def run(songs, **options):
        results = [DownloadResult("A", "Dudosa", status="skipped", file_path=folder / "record.mp3")]
        sink.on_result(results[0])
        return results  # interrupted before the next request

    producer.side_effect = run

    async def scenario():
        app = make_dashboard(folder, "skip", sink, producer)
        async with app.run_test(size=(80, 24)) as pilot:
            await finish(app, pilot)
            assert producer.call_args.args[0] == {"A": ["Dudosa", "Nueva"]}
            assert producer.call_args.kwargs["skip_existing"]
            assert "1/2" in app.query_one("#progress").content.plain
            assert "2 fuera del lote" in app.query_one("#progress").content.plain
            summary = app.query_one("#summary").content.plain
            assert "1 con alertas" in summary and "0 fallos" in summary
            assert app.cell(("A", "Dudosa"), "library").plain == "Descargada ⚠"
            assert app.cell(("A", "Dudosa"), "state").plain == "Omitida"
            assert app.cell(("A", "Nueva"), "library").plain == "Sin registro"
            assert app.cell(("A", "Protegida"), "library").plain == "Fallida"
            assert app.cell(("A", "Protegida"), "state").plain == "Omitida"
            assert "Grabación con alerta" in app.content.content.plain
            await pilot.press("down")
            assert "Fallida · HTTP 403" in app.content.content.plain
            assert "Fallo anterior omitido" in app.content.content.plain
            for width in (80, 95, 128):
                await pilot.resize_terminal(width, 30)
                await pilot.pause()
                assert app.table.max_scroll_x == 0
                assert {"library", "state"} <= app.cols.keys()
            app.filter_index = 2
            assert [key for key in app.queue if app.visible(key)] == [("A", "Dudosa")]
            app.filter_index = 3
            assert not any(app.visible(key) for key in app.queue)
            app.filter_index = 6
            assert sum(app.visible(key) for key in app.queue) == 3
            app.search_text = "403"
            assert [key for key in app.queue if app.visible(key)] == [("A", "Fallida")]

    asyncio.run(scenario())
    assert initial == (load_state(folder), load_retry_details(folder))
    db = History(folder)
    try:
        assert db.unfinished()[2] == {"A": ["Nueva"]}
    finally:
        db.close()


def test_only_failed_keeps_global_retry_queue_out_of_list(folder):
    async def scenario():
        producer = Mock(return_value=[])
        app = make_dashboard(folder, "only", TerminalEvents(), producer)
        async with app.run_test() as pilot:
            await finish(app, pilot)
            assert producer.call_args.args[0] == {"A": ["Fallida", "Protegida"]}
            assert list(app.queue) == [("A", "Fallida"), ("A", "Protegida")]

    asyncio.run(scenario())


def test_selected_failure_succeeds_and_other_attempts_stay_untouched(folder):
    sink = TerminalEvents()
    initial = load_retry_details(folder)

    def run(songs, **options):
        assert songs == {"A": ["Dudosa", "Protegida", "Nueva"]}
        state = load_state(folder)
        path = folder / "new.mp3"
        path.touch()
        state["downloads"]["A::Protegida"] = dict(
            status="downloaded",
            file_path=str(path),
            source="youtube",
            final_candidate_id="abcdefghijk",
        )
        save_state(state, folder)
        result = DownloadResult("A", "Protegida", status="downloaded", file_path=path)
        sink.on_result(result)
        return [result]

    async def scenario():
        app = make_dashboard(folder, "reasons", sink, run)
        app.retry_reasons = frozenset({"drm"})
        async with app.run_test() as pilot:
            await finish(app, pilot)
            assert app.cell(("A", "Protegida"), "library").plain == "Descargada"
            assert app.cell(("A", "Fallida"), "state").plain == "Omitida"

    asyncio.run(scenario())
    assert load_retry_details(folder) == [r for r in initial if r["song"] != "Protegida"]
    assert DownloadPlan.preview(SONGS, folder, Config()).counts() == {"http_403": 1}
