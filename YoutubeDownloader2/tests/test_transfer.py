import shutil
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock

import pytest

from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.downloader import execute_download
from ytdl_core.events import DownloaderEvents
from ytdl_core.transfer import TransferControl, classify
from ytdl_core.cli.tui_workers import Workers


def test_real_concurrent_admission_and_recovery():
    """Two 503s among eight active requests, followed by healthy responses."""
    timeline = []
    reduced = threading.Event()
    connected = threading.Barrier(8, timeout=10)
    arrivals = []
    guard = threading.Lock()

    class Server(ThreadingHTTPServer):
        request_queue_size = 32

    class Origin(BaseHTTPRequestHandler):
        def do_GET(self):
            with guard:
                number = len(arrivals)
                arrivals.append(self.path)
            if number < 8:
                connected.wait()
            if number < 2:
                self.send_error(503)
            else:
                if not reduced.wait(10):
                    self.send_error(500)
                    return
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"OK")

    def observe(event):
        timeline.append(event)
        if event["action"] == "reduce":
            reduced.set()

    def transfer(url, folder, fmt, quality, artist, song, *args):
        conn = HTTPConnection(*server.server_address, timeout=15)
        try:
            conn.request("GET", "/" + song)
            response = conn.getresponse()
            if response.read() == b"OK":
                return Path(song), ""
            return None, f"HTTP Error {response.status}"
        finally:
            conn.close()

    control = TransferControl(8, Config(RETRY_BACKOFF_BASE=0), DownloaderEvents(), observe=observe)
    stop = threading.Event()

    def request(i):
        return control.run(
            transfer, "http://127.0.0.1/", None, "mp3", "192", "Artist", str(i), stop
        )

    with Server(("127.0.0.1", 0), Origin) as server:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with ThreadPoolExecutor(max_workers=8) as pool:
                results = list(pool.map(request, range(49)))
        finally:
            server.shutdown()
            t.join(2)
    assert len(arrivals) == 51 and all(p and not error for p, error in results)
    assert [e["limit"] for e in timeline if e["action"] in ("reduce", "increase")] == [
        4,
        5,
        6,
        7,
        8,
    ]
    assert all(e["active"] <= e["limit"] for e in timeline if e["action"] == "start")
    assert max(e["active"] for e in timeline) == 8 and timeline[-1]["active"] == 0


@pytest.mark.parametrize("pipeline", [True, False])
def test_deferred_keeps_choice_and_publishes_once(tmp_path, monkeypatch, pipeline):
    cfg = Config(PIPELINE_ENABLED=pipeline, RETRY_BACKOFF_BASE=0, PERFORMANCE_HISTORY=False)
    events = Mock(spec=DownloaderEvents)
    dl = MusicDownloader(events=events, config=cfg, workers=2)
    calls = []
    selected = []

    def select(job):
        selected.append(job.song)
        job.url = "https://www.youtube.com/watch?v=" + job.song
        job.best = {"webpage_url": job.url}
        return True

    def transfer(url, folder, fmt, quality, artist, song, *args):
        assert url.endswith("=" + song)
        calls.append(song)
        if song == "A" and calls.count("A") == 1:
            return None, "HTTP Error 403"
        if song == "B" and calls.count("B") == 1:
            return None, "ConnectionResetError(10054)"
        return folder / (song + ".mp3"), ""

    monkeypatch.setattr(dl, "_prime_catalogs", lambda *a: None)
    monkeypatch.setattr(dl, "_stage_select", select)
    monkeypatch.setattr(dl, "_stage_verify", lambda job: True)
    monkeypatch.setattr(
        dl, "_stage_finalize", lambda job: setattr(job.result, "status", "downloaded")
    )
    monkeypatch.setattr("ytdl_core.core.execute_download", transfer)
    results = dl.download_batch({"Artist": ["A", "B", "C"]}, tmp_path)
    assert sorted(selected) == ["A", "B", "C"]
    assert sorted(calls) == ["A", "A", "B", "B", "C"] and calls[-1] == "A"
    assert [r.song for r in results] == ["A", "B", "C"]
    assert all(r.status == "downloaded" for r in results)
    assert events.on_result.call_count == 3
    events.on_deferred.assert_called_once_with("Artist", "A", "HTTP 403")
    events.on_download_failed.assert_not_called()


def test_network_wait_and_deferred_display():
    workers = Workers()
    key, row = ("Artist", "Track"), {}
    workers.pools({"download": 8}, 1, None)
    workers.change(key, row, "worker", ("download", "running"), 0)
    workers.change(key, row, "net_wait", "YouTube", 1)
    assert workers.jobs[key].waiting(2)
    workers.change(key, row, "stage", "Descargando", 3)
    assert workers.jobs[key].stage == "download"
    workers.change(key, row, "deferred", "HTTP 403", 4)
    assert "para el final" in workers.panel({key: row}, 8, 130, 2, "cyan", "red").plain
    assert not workers.jobs[key].stalled(500)
    notice = workers.network_update(
        dict(
            source="YouTube",
            active=0,
            maximum=8,
            limit=2,
            action="pause",
            until=30,
            counts={"ok": 2, "connection_reset": 3},
        )
    )
    assert "pausa" in notice
    line = workers.network_line(20, 140, "cyan", "red").plain
    assert all(word in line for word in ("YouTube", "00:10", "2/8", "cortes 3"))


def test_fixed_still_respects_429_and_cancel():
    control = TransferControl(8, Config(ADAPT_WORKERS=False), DownloaderEvents())
    stop = threading.Event()
    ticket = control._enter("YouTube", stop, "a", "s")
    control._leave("YouTube", ticket, "http_429")
    src = control.sources["YouTube"]
    assert src.limit == 8 and src.breaker.is_open
    stop.set()
    assert control._enter("YouTube", stop, "a", "s") is None


@pytest.mark.parametrize(
    "message, expected",
    [
        ("HTTP Error 403: Forbidden", "http_403"),
        ("HTTP Error 429: Too many requests", "http_429"),
        ("HTTP Error 503", "server_error"),
        ("ConnectionResetError(10054)", "connection_reset"),
        ("read timed out", "timeout"),
        ("HTTP Error 404", "other"),
        ("DRM protected", "other"),
    ],
)
def test_classification(message, expected):
    assert classify(message) == expected


def test_cutback_recovery_and_one_probe():
    now = [0.0]
    stop = threading.Event()
    control = TransferControl(8, Config(), DownloaderEvents(), clock=lambda: now[0])

    def enter(name="YouTube"):
        return control._enter(name, stop, "a", "s")

    def finish(cause="ok"):
        control._leave("YouTube", enter(), cause)

    stale = enter()
    finish("connection_reset")
    finish("timeout")
    src = control.sources["YouTube"]
    assert src.limit == 4
    finish("http_403")
    assert src.limit == 2 and src.breaker.is_open
    control._leave("YouTube", stale, "ok")
    assert src.breaker.is_open
    control._leave("SoundCloud", enter("SoundCloud"), "ok")
    assert control.sources["SoundCloud"].limit == 8
    now[0] = 16
    ticket = enter()
    assert ticket[1] and not src.breaker.allow()
    control._leave("YouTube", ticket, "ok")
    for _ in range(28):
        finish()
    assert src.limit == 8 and src.active == 0


def test_waiters_after_a_cut_do_not_start_until_capacity_is_available():
    events = Mock(spec=DownloaderEvents)
    ready = threading.Event()
    events.on_network_wait.side_effect = lambda *a: ready.set()
    control = TransferControl(4, Config(), events)
    stop = threading.Event()

    def enter():
        return control._enter("YouTube", stop, "a", "s")

    tickets = [enter() for _ in range(4)]
    control._leave("YouTube", tickets[0], "connection_reset")
    control._leave("YouTube", tickets[1], "timeout")
    acquired = []
    waiter = threading.Thread(target=lambda: acquired.append(enter()), daemon=True)
    waiter.start()
    assert ready.wait(2) and not acquired
    control._leave("YouTube", tickets[2], "ok")
    waiter.join(2)
    assert len(acquired) == 1
    assert control.sources["YouTube"].active == 2
    control._leave("YouTube", acquired[0], "ok")
    control._leave("YouTube", tickets[3], "ok")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="local FFmpeg required")
def test_real_http_resume(tmp_path):
    """Deliberately drop a loopback transfer and require a matching Range request."""
    payload = subprocess.check_output(
        [
            "ffmpeg",
            "-loglevel",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=duration=4",
            "-f",
            "wav",
            "pipe:1",
        ]
    )
    offsets = []

    class Origin(BaseHTTPRequestHandler):
        def do_GET(self):
            start = int(self.headers.get("Range", "bytes=0-").split("=")[1].split("-")[0])
            offsets.append(start)
            self.send_response(206 if start else 200)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Content-Length", str(len(payload) - start))
            if start:
                self.send_header(
                    "Content-Range", f"bytes {start}-{len(payload) - 1}/{len(payload)}"
                )
            self.end_headers()
            self.wfile.write(payload[start:] if start else payload[:65536])

    events = Mock(spec=DownloaderEvents)
    control = TransferControl(2, Config(RETRY_BACKOFF_BASE=0), events)
    with ThreadingHTTPServer(("127.0.0.1", 0), Origin) as server:
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            url = f"http://127.0.0.1:{server.server_port}/track.wav"
            path, error = control.run(
                execute_download, url, tmp_path, "mp3", "192", "Artist", "Song", threading.Event()
            )
        finally:
            server.shutdown()
            t.join(2)
    assert path and path.is_file(), (error, offsets)
    assert path == tmp_path / "Artist" / "Song.mp3"
    # The generic extractor also makes metadata requests starting at zero.
    assert offsets[0] == 0 and 0 < offsets[-1] <= 65536
    events.on_partial_resume.assert_called_once_with("Artist", "Song", offsets[-1])
    assert not list(tmp_path.rglob("*.part"))
