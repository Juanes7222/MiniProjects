"""Compare real downloads of previously denied YouTube recordings in isolation.

Run with python -m tools.benchmark_403 --run --report PATH.jsonl.
The output is a new file. No audio, signed URLs or raw exceptions are retained.
"""

from __future__ import annotations

import argparse
import json
import random
import re
import shutil
import subprocess
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from importlib.metadata import version
from pathlib import Path

from ytdl_core.config import Config
from ytdl_core.downloader import execute_download
from ytdl_core.events import DownloaderEvents


def targets(folder):
    queue = json.loads((folder / "retry_queue.json").read_text("utf-8"))["items"]
    state = json.loads((folder / ".download_state.json").read_text("utf-8"))["downloads"]
    rows = []
    for item in queue:
        if not re.search(r"HTTP(?: Error)?[ :]+403\b", item["reason"], re.I):
            continue
        artist, song = item["artist"], item["song"]
        entry = state[f"{artist}::{song}"]
        video = entry["final_candidate_id"]
        if not re.fullmatch(r"[\w-]{11}", video or "", re.ASCII) or entry.get("url") != (
            f"https://www.youtube.com/watch?v={video}"
        ):
            raise ValueError(f"Cannot verify the original YouTube URL for {artist} / {song}")
        rows.append(dict(artist=artist, song=song, video=video, expected=entry["duration_seconds"]))
    if not rows or len({r["video"] for r in rows}) != len(rows):
        raise ValueError("Empty or duplicated cohort")
    return rows


def schedule(rows, widths):
    """Rotate each cohort through all levels, changing the first level across cohorts."""
    shuffled = list(rows)
    random.Random(403).shuffle(shuffled)
    n = len(widths)
    for group in range(n):
        cohort = shuffled[group::n]
        for slot in range(n):
            yield group, slot, widths[(group + slot) % n], cohort


def verify(path, expected):
    # Decode the entire MP3 and compare decoded time, not just the header.
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-xerror",
            "-nostdin",
            "-threads",
            "1",
            "-i",
            str(path),
            "-map",
            "0:a:0",
            "-progress",
            "pipe:1",
            "-f",
            "null",
            "-",
        ],
        capture_output=True,
        timeout=90,
    )
    times = re.findall(rb"out_time_us=(\d+)", proc.stdout)
    if proc.returncode or not times:
        return "decode_error", None
    seconds = round(int(times[-1]) / 1e6, 3)
    return ("ok" if expected and abs(seconds - expected) <= 3 else "duration"), seconds


def attempt(row, stop, quality):
    if stop.is_set():
        return dict(row, status="cancelled")
    start = time.monotonic()
    record = dict(row, started=datetime.now(timezone.utc).isoformat(timespec="milliseconds"))
    timings = {}
    try:
        with tempfile.TemporaryDirectory(prefix="ytdl-trial-") as td:
            path, error = execute_download(
                f"https://www.youtube.com/watch?v={row['video']}",
                Path(td),
                "mp3",
                quality,
                row["artist"],
                row["song"],
                DownloaderEvents(),
                Config(RETRY_ATTEMPTS=1, YTDLP_DOWNLOAD_RETRIES=0),
                stop,
                timings=timings,
            )
            record.update(download_s=round(time.monotonic() - start, 3), timings=timings)
            if path is None:
                code = re.search(r"HTTP(?: Error)?[ :]+([45]\d\d)\b", error, re.I)
                if code:
                    status = "http_" + code[1]
                elif "connectionreseterror" in error.lower() or "10054" in error:
                    status = "connection_reset"
                elif "timed out" in error.lower():
                    status = "timeout"
                elif "not a bot" in error.lower() or "rate-limit" in error.lower():
                    status = "rate_limit"
                else:
                    status = "download_error"
                if status in ("http_429", "rate_limit"):
                    stop.set()
                record.update(status=status)
            else:
                status, decoded = verify(path, row["expected"])
                record.update(status=status, decoded=decoded, size=path.stat().st_size)
    except Exception as exc:
        record.update(status="exception", error_type=type(exc).__name__)
    record.update(elapsed_s=round(time.monotonic() - start, 3))
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--library", type=Path, default=Path("downloads"))
    parser.add_argument("--report", type=Path, required=True)
    parser.add_argument("--workers", nargs="+", type=int, default=[2, 4, 8])
    parser.add_argument("--quality", choices=["128", "192", "256", "320"], default="192")
    parser.add_argument("--run", action="store_true", help="Perform the full transfers")
    args = parser.parse_args()
    rows = targets(args.library)
    if len(set(args.workers)) != len(args.workers) or not all(1 <= w <= 8 for w in args.workers):
        parser.error("Choose distinct worker counts between 1 and 8")
    if len(rows) // len(args.workers) < max(args.workers):
        parser.error("Too few recordings to saturate each pool")
    print(f"{len(rows)} videos, {len(args.workers) * len(rows)} downloads", flush=True)
    if not args.run:
        return
    if not shutil.which("ffmpeg"):
        parser.error("ffmpeg required")
    stop = threading.Event()
    with args.report.open("x", encoding="utf-8") as report:

        def save(**data):
            print(json.dumps(data, ensure_ascii=False), file=report, flush=True)

        save(
            type="plan",
            workers=args.workers,
            count=len(rows),
            quality=args.quality,
            yt_dlp=version("yt-dlp"),
            ejs=version("yt-dlp-ejs"),
        )
        for group, slot, width, cohort in schedule(rows, args.workers):
            block = dict(group=group, slot=slot, workers=width)
            start = time.monotonic()
            print(block, flush=True)
            with ThreadPoolExecutor(max_workers=width) as pool:
                futures = [pool.submit(attempt, row, stop, args.quality) for row in cohort]
                for future in as_completed(futures):
                    result = future.result()
                    save(type="attempt", **block, **result)
                    print(result["video"], result["status"], result.get("elapsed_s"), flush=True)
            save(type="block", **block, seconds=round(time.monotonic() - start, 3))
            if stop.is_set():
                raise SystemExit("Stopped due to rate limit or disk space")


if __name__ == "__main__":
    main()
