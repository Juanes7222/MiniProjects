"""Paired fixed/adaptive replay with the same URLs, retries, conversion and validation."""

from __future__ import annotations

import argparse
import json
import random
import shutil
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from tools.benchmark_403 import targets, verify
from ytdl_core.config import Config
from ytdl_core.downloader import execute_download
from ytdl_core.events import DownloaderEvents
from ytdl_core.transfer import TransferControl, classify


def replay(history, workers):
    """Replay observed outcomes in completion order, without estimating new speeds."""
    clock = [0.0]
    trace = []
    control = TransferControl(
        workers, Config(), DownloaderEvents(), clock=lambda: clock[0], observe=trace.append
    )
    stop = threading.Event()
    for row in history:
        if row["type"] != "attempt" or row["workers"] != workers:
            continue
        src = control.sources.get("YouTube")
        if src:
            clock[0] += src.breaker.cooldown_remaining()
        ticket = control._enter("YouTube", stop, row["artist"], row["song"])
        control._leave("YouTube", ticket, row["status"], video=row["video"])
    return [
        dict(action=x["action"], after=sum(x["counts"].values()), limit=x["limit"])
        for x in trace
        if x["action"] not in ("start", "finish")
    ]


class Recorder(DownloaderEvents):
    def __init__(self, mode, save):
        self.mode = mode
        self.save = save

    def on_network(self, update):
        self.save("network", mode=self.mode, **update)

    def on_partial_resume(self, artist, song, offset):
        self.save("resume", mode=self.mode, artist=artist, song=song, offset=offset)


def run(rows, save, folder, workers):
    stop = threading.Event()
    controllers = {}
    pending = {"adaptive": [], "fixed": []}
    for mode in pending:
        controllers[mode] = TransferControl(
            workers, Config(ADAPT_WORKERS=mode == "adaptive"), Recorder(mode, save)
        )

    def download(row):
        start = time.monotonic()
        control = controllers[mode]
        path, error = control.run(
            execute_download,
            "https://www.youtube.com/watch?v=" + row["video"],
            folder / mode,
            "mp3",
            "192",
            row["artist"],
            row["song"],
            stop,
            deferred=deferred,
        )
        result = dict(row)
        if path:
            status, decoded = verify(path, row["expected"])
            result.update(decoded=decoded, size=path.stat().st_size)
            path.unlink()
        else:
            status = classify(error)
        again = not path and not deferred and control.can_defer(error)
        save(
            "pass",
            mode=mode,
            deferred=deferred,
            again=again,
            status=status,
            seconds=round(time.monotonic() - start, 3),
            **result,
        )
        return row if again else None

    rng = random.Random(403)
    rows = list(rows)
    rng.shuffle(rows)
    for index, modes in enumerate(
        (("adaptive", "fixed"), ("fixed", "adaptive"), ("adaptive", "fixed"))
    ):
        deferred = index == 2
        for mode in modes:
            group = pending[mode] if deferred else rows[index::2]
            if not group:
                continue
            start = time.monotonic()
            save("begin", mode=mode, group=index, count=len(group))
            with ThreadPoolExecutor(max_workers=workers) as executor:
                retry = [r for r in executor.map(download, group) if r]
            save("end", mode=mode, group=index, seconds=round(time.monotonic() - start, 3))
            pending[mode].extend(retry)
            if stop.is_set():
                raise SystemExit("Interrupted")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--run", action="store_true")
    parser.add_argument("--replay", type=Path, help="Replay a previous benchmark_403 JSONL offline")
    parser.add_argument("--library", type=Path, default=Path("downloads"))
    parser.add_argument("--report", type=Path)
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=8)
    args = parser.parse_args()
    if args.replay:
        history = [json.loads(line) for line in args.replay.read_text("utf8").splitlines()]
        print(json.dumps(replay(history, args.workers), ensure_ascii=False))
        return
    rows = targets(args.library)
    print(f"{len(rows)} videos, two modes, ceiling {args.workers}", flush=True)
    if not args.run:
        return
    if not args.report:
        parser.error("--run requires --report")
    if not shutil.which("ffmpeg"):
        parser.error("ffmpeg required")
    write_lock = threading.Lock()
    with args.report.open("x", encoding="utf8", newline="\n") as stream:

        def save(kind, **record):
            with write_lock:
                stamp = datetime.now(timezone.utc).isoformat(timespec="milliseconds")
                record.pop("until", None)
                print(
                    json.dumps(dict(type=kind, at=stamp, **record), ensure_ascii=False),
                    file=stream,
                    flush=True,
                )
                if kind == "pass":
                    print(record["mode"], record["video"], record["status"], flush=True)

        save(
            "plan",
            count=len(rows),
            workers=args.workers,
            yt_dlp=version("yt-dlp"),
            ejs=version("yt-dlp-ejs"),
            quality="192",
        )
        with tempfile.TemporaryDirectory(prefix="ytdl-comparison-") as td:
            run(rows, save, Path(td), args.workers)
        save("finished")


if __name__ == "__main__":
    main()
