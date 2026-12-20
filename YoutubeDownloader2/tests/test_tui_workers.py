"""Offline interaction and worker accounting tests for the terminal."""

import asyncio
import json
import threading
import time
from unittest.mock import Mock

import pytest

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_events import TerminalEvents
from ytdl_core.cli.tui_workers import Throughput, Workers
from ytdl_core.config import Config
from ytdl_core.performance import Admission
from ytdl_core.result import DownloadResult
from ytdl_core.ytdlp_options import make_progress_hook

CAPS = {"search": 4, "verify": 3, "download": 4, "finalize": 2}
PAIR = ("Cantante", "Título compartido con más de treinta caracteres")
OTHER = (PAIR[0], PAIR[1] + " en vivo")


def test_progress_preserves_full_title_and_retry_boundary():
    sink = TerminalEvents()
    for pair, percent in ((PAIR, 10), (OTHER, 60)):
        hook = make_progress_hook(sink, *pair)
        for i in range(percent + 1):
            hook(dict(status="downloading", downloaded_bytes=i, total_bytes=100, speed=1024))
    assert sink.messages.qsize() == 2
    sink.on_download_retry(*PAIR, 1, 3, "HTTP Error 429 https://host/?secret", 5)
    sink.on_download_resume(*PAIR)
    make_progress_hook(sink, *PAIR)(dict(status="finished", total_bytes=100))
    for pair, percent in ((PAIR, 10), (OTHER, 60)):
        kind, key, data = sink.messages.get_nowait()
        assert key == pair and kind == "progress"
        assert sink.read_progress(key, data)[1:] == (percent, 1024, percent, 100)
    kind, key, (_, data) = sink.messages.get_nowait()
    assert kind == "retry" and data == (1, 3, "HTTP 429", 5)
    assert sink.messages.get_nowait()[0] == "stage"
    _, key, packet = sink.messages.get_nowait()
    assert key == PAIR and sink.read_progress(key, packet)[1:] == (100, 0, 100, 100)


def test_wait_times_saturation_and_resource_limits():
    work = Workers()
    admission = Admission(CAPS)
    work.pools(CAPS, 10, admission)
    rows = {PAIR: {}, OTHER: {}}

    def paint(t, paused=False):
        return work.panel(rows, t, 180, 4, "cyan", "yellow", paused).plain

    work.change(PAIR, rows[PAIR], "worker", ("search", "running"), 1)
    work.change(PAIR, rows[PAIR], "stage", "IA · Kev", 2)
    work.change(OTHER, rows[OTHER], "worker", ("search", "admission"), 2)
    admission.adjust(20, 96)
    line = paint(3)
    assert "1 IA" in line and "1/1 de 4" in line and "RAM 96%" in line
    assert "cola 9" in line and "al límite" not in line
    assert "Búsqueda al límite" in paint(9)
    assert "al límite" not in paint(10, True)
    work.change(PAIR, rows[PAIR], "worker", ("verify", "queue"), 11)
    work.change(OTHER, rows[OTHER], "worker", ("search", "running"), 11)
    assert work.counts["search"] == 1 and work.seconds["search"] == 10
    assert work.jobs[PAIR].target == "verify"
    work.change(PAIR, rows[PAIR], "worker", ("verify", "admission"), 14)
    work.change(PAIR, rows[PAIR], "worker", ("verify", "running"), 15)
    assert work.wait_seconds["verify"] == 4
    assert "2 sin avance" in paint(46)
    assert "sin avance" in work.panel(rows, 46, 50, 1, "cyan", "yellow").plain
    work.finish(PAIR, 47)
    work.finish(OTHER, 47)
    assert not work.jobs


def test_clock_uses_recent_completions_and_excludes_pause():
    tracker = Throughput(0)
    assert tracker.estimate(1, 5, 100, False) is None
    assert tracker.estimate(10, 10, 90, False) == "01:30"
    assert tracker.estimate(10, 10, 90, True) is None
    assert tracker.estimate(120, 10, 90, False) == "01:30"
    for t in range(121, 185):
        tracker.estimate(t, 10 + (t - 120) * 2, 100, False)
    assert tracker.estimate(185, 140, 100, False) == "00:50"


@pytest.mark.parametrize("count", [10, 2000])
def test_monitor_live_filters_selection_and_resize(tmp_path, count):
    sink = TerminalEvents()
    pairs = [PAIR, OTHER, ("Otro", "A"), ("Otro", "B")]
    songs = {
        "Antes": [str(i) for i in range(count - 4)],
        PAIR[0]: [PAIR[1], OTHER[1]],
        "Otro": ["A", "B"],
    }
    args = parse_args(["--data", json.dumps(songs), "--output", str(tmp_path), "--tui"])
    end = threading.Event()

    def producer(*args, **kwargs):
        sink.on_session_start(count)
        sink.on_worker_pools(CAPS, count)
        sink.on_network(
            dict(
                source="YouTube",
                action="reduce",
                active=4,
                limit=4,
                maximum=8,
                until=0.0,
                counts={"ok": 5, "connection_reset": 2},
            )
        )
        for pair in pairs:
            sink.admit_song(*pair)
            sink.on_worker_stage(*pair, "download")
            sink.on_download_start(*pair, "")
            sink.on_download_progress(*pair, 50, 2**20, 2**20, 2**21)
        end.wait(12)
        return []

    async def scenario():
        app = Dashboard(args, Config(), songs, sink, Mock(download_batch=producer))
        async with app.run_test(size=(128, 38)) as pilot:
            try:
                await pilot.pause(0.25)
                assert sum(app.speed.values()) == 4 * 2**20
                assert "4/4" in app.panel.content.plain
                assert "límite 4/8" in app.panel.content.plain
                assert "cortes 2" in app.panel.content.plain
                await pilot.press("w", "down")
                assert len(app.keys) == 4 and app.selected() == OTHER
                assert "1.0 / 2.0 MiB" in app.content.content.plain
                sink.on_download_retry(*PAIR, 1, 3, "HTTP 429", 10)
                sink.on_result(DownloadResult(*pairs[-1], status="failed"))
                await pilot.pause(0.2)
                assert app.selected() == OTHER and len(app.keys) == 2
                assert sum(app.speed.values()) == 2 * 2**20
                assert "HTTP 429" in app.panel.content.plain
                await pilot.press("w")
                assert app.keys == [PAIR] and "reintento en" in app.content.content.plain
                await pilot.press("w")
                assert app.keys == [pairs[-1]]
                await pilot.press("w")
                assert len(app.keys) == count
                assert app.table.get_cell(str(app.positions[pairs[-1]]), "state").plain == "Fallida"
                sink.on_download_progress(*PAIR, 84, 2**20, 84, 100)
                await pilot.pause(0.2)
                assert "84.0%" in app.cell(PAIR, "state").plain
                assert sum(app.speed.values()) == 3 * 2**20
                await pilot.resize_terminal(80, 24)
                await pilot.pause(0.15)
                assert app.panel.size.height == 2 and not app.inspector.display
                assert "Red 4/8" in app.panel.content.plain
                await pilot.press("w")
                assert len(app.keys) == 3
                app.work.jobs[PAIR].changed = time.monotonic() - 35
                app.tick()
                assert "sin avance" in app.panel.content.plain and PAIR not in app.speed
                await pilot.press("w", "enter")
                assert app.selected() == PAIR and app.expanded
                sink.on_result(DownloadResult(*PAIR, status="downloaded"))
                await pilot.pause(0.22)
                assert app.selected() == PAIR and "Descargada" in app.content.content.plain
                await pilot.press("escape")
                assert PAIR not in app.keys
            finally:
                end.set()
            await pilot.pause(0.25)
            assert not app.running and not app.speed and not app.work.jobs
            assert not app.panel.display and len(app.keys) == count

    asyncio.run(scenario())
