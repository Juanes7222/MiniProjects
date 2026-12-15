"""Offline stress test of the Textual application and the real worker pools."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import textual

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_events import TerminalEvents
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.ytdlp_options import make_progress_hook


def percentile(values, fraction=0.95):
    return (
        round(sorted(values)[max(0, math.ceil(len(values) * fraction) - 1)] * 1000, 2)
        if values
        else None
    )


async def run(n, count, folder, size, capture=None):
    songs = {"Ensayo": [f"Una canción con un título muy largo {i}" for i in range(count)]}
    args = parse_args(
        ["--data", json.dumps(songs), "--output", str(folder), "--workers", str(n), "--tui"]
    )
    sink = TerminalEvents()
    config = Config()
    config.SEARCH_WORKERS = config.VERIFY_WORKERS = n
    config.DOWNLOAD_WORKERS = config.POST_WORKERS = n
    config.ADAPT_WORKERS = False
    config.PERFORMANCE_HISTORY = False
    dl = MusicDownloader(config=config, events=sink, workers=n)
    delay = max(0.001, n * 3 / count)

    def select(job):
        pair = job.artist, job.song
        sink.on_search_start(*pair, "parallel sources")
        sink.on_search_sources(*pair, ["youtube", "ytmusic_api"])
        time.sleep(delay / 2)
        sink.on_inference_start(*pair, "Decider")
        time.sleep(delay / 2)
        sink.on_candidates_scored(*pair, [({"title": job.song, "_source": "youtube"}, 80, {})])
        return True

    def verify(job):
        sink.on_fingerprint_start(job.artist, job.song, 60)
        time.sleep(delay / 2)
        return True

    def fetch(job):
        pair = job.artist, job.song
        sink.on_download_start(*pair, "")
        hook = make_progress_hook(sink, *pair)
        index = int(job.song.split()[-1])
        if index % 41 == 0:
            sink.on_download_retry(*pair, 1, 3, "HTTP 429", delay)
            time.sleep(delay)
            sink.on_download_resume(*pair)
        for i in range(1, 21):
            hook(
                dict(
                    status="downloading",
                    total_bytes=1024000,
                    downloaded_bytes=i * 51200,
                    speed=1048576,
                )
            )
            if i == 10:
                time.sleep(delay)
        hook(dict(status="finished", total_bytes=1024000))
        if index % 53 == 0:
            job.result.status = "failed"
            job.result.reason = "Error simulado"
            return False
        return True

    def finalize(job):
        time.sleep(delay / 3)
        job.result.status = "downloaded"

    samples: list[float] = []
    keys: list[float] = []
    loops: list[float] = []
    peaks: dict[str, int] = {}

    class Probe(Dashboard):
        def drain(self):
            before = time.monotonic()
            super().drain()
            samples.append(time.monotonic() - before)
            for name in self.work.caps:
                busy = sum(j.stage == name for j in self.work.jobs.values())
                peaks[name] = max(peaks.get(name, 0), busy)
                assert busy <= n, (name, busy, n)

        def action_workers(self):
            super().action_workers()
            self.call_after_refresh(
                lambda started=sent[-1]: keys.append(time.monotonic() - started)
            )

    app = Probe(args, config, songs, sink, dl)
    sent: list[float] = []
    started = time.monotonic()
    with (
        patch.object(dl, "_prime_catalogs", lambda jobs: None),
        patch.object(dl, "_stage_select", select),
        patch.object(dl, "_stage_verify", verify),
        patch.object(dl, "_stage_fetch", fetch),
        patch.object(dl, "_stage_finalize", finalize),
    ):
        async with app.run_test(size=size) as pilot:
            key_task = None
            ready = time.monotonic()
            prev = ready
            captured = False
            while app.running:
                await asyncio.sleep(0.02)
                now = time.monotonic()
                loops.append(max(0, now - prev - 0.02))
                prev = now
                if now - started > 100:
                    raise TimeoutError("Batch did not finish")
                if app.running and (
                    key_task is None or (key_task.done() and now - sent[-1] > 0.36)
                ):
                    sent.append(now)
                    key_task = asyncio.create_task(pilot.press("w"))
                if capture and not captured and now - ready > 0.28 and app.work.jobs:
                    captured = True
                    capture(app)
            end = time.monotonic()
            if key_task:
                await key_task
            await asyncio.sleep(0.15)
            assert not app.failure, app.failure
            assert app.completed() == count == len(sink.published)
            assert len(app.past) == min(count, 2000)
            assert all(
                r.get("status") == ("failed" if i % 53 == 0 else "downloaded")
                for i, r in enumerate(app.queue.values())
            )
            assert len(app.work.elapsed) == count
            assert not app.speed and not app.work.jobs
            assert app.work.caps == dict(dl._pipeline_specs())
            assert keys and len(keys) == len(sent), (keys, sent)
            return dict(
                workers_per_stage=n,
                songs=count,
                startup_ms=round(1000 * (ready - started), 1),
                seconds=round(end - ready, 2),
                peak=peaks,
                refreshes=len(samples),
                drain_p95_ms=percentile(samples),
                loop_delay_p95_ms=percentile(loops),
                loop_delay_max_ms=percentile(loops, 1),
                keys=len(keys),
                key_refresh_median_ms=percentile(keys, 0.5),
                key_refresh_p95_ms=percentile(keys),
                key_refresh_max_ms=percentile(keys, 1),
                failures=sum(r["status"] == "failed" for r in app.queue.values()),
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workers", nargs="+", type=int, default=[1, 4, 8, 16, 32])
    parser.add_argument("--songs", type=int, default=2000)
    parser.add_argument("--size", nargs=2, type=int, default=[128, 38])
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.songs < 2 or min(args.workers) < 1 or max(args.workers) > 64:
        parser.error("Use at least two songs and 1 to 64 workers per stage.")
    results = []
    for n in args.workers:
        with tempfile.TemporaryDirectory() as folder:
            row = asyncio.run(run(n, args.songs, Path(folder), tuple(args.size)))
            print(row, flush=True)
            results.append(row)
    if args.output:
        args.output.write_text(
            json.dumps(dict(textual=textual.__version__, size=args.size, results=results), indent=2)
            + "\n",
            encoding="utf8",
        )


if __name__ == "__main__":
    main()
