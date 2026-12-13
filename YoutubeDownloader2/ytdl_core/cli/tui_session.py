"""Terminal session operations and local, replayable decision history."""

from __future__ import annotations

import json
import re
import sqlite3
import time
from contextlib import suppress
from pathlib import Path

from rich.console import Console

from ..active_review import prioritize
from ..editions import unresolved
from ..json_io import write_json_atomic
from ..matching import media_id, platform
from ..reports import export_report, update_json_file
from ..retry_queue import record_retry_queue
from ..state import load_state
from . import report_unverified
from .dry_run import preview_search
from .review import _build_candidates, _regenerate_not_verified, _update_state, save_feedback


def run_batch(args, config, dl, events, songs, retry=False):
    try:
        if args.dry_run:
            for artist, titles in songs.items():
                for song in titles:
                    if not events.admit_song(artist, song):
                        return
                    events.on_search_start(artist, song, "")
                    try:
                        found, ranked, notes = preview_search(artist, song, args, config)
                        events.on_candidates_scored(artist, song, ranked)
                        data = dict(
                            status="unmatched",
                            reason=next(
                                iter(notes), "Ningún candidato superó los criterios de selección"
                            ),
                        )
                        if found:
                            data = dict(
                                status="preview",
                                matched_title=found.get("title"),
                                channel=found.get("channel") or found.get("uploader"),
                                album=found.get("album"),
                                duration_seconds=found.get("duration"),
                                decision_needs_review=bool(unresolved(found)),
                                source=found.get("_source"),
                                heuristic_score=found.get("_composite_score"),
                                final_candidate_id=media_id(found),
                            )
                    except Exception as error:
                        data = dict(status="failed", reason=str(error))
                    events.messages.put(("result", (artist, song), data))
        elif args.verify:
            results = dl.verify_library(songs, args.output, args.format)
            if not events.stopped.is_set():
                if args.report:
                    export_report([r.to_dict() for r in results], args.output, args.report)
                missing: dict[str, list[str]] = {}
                for r in results:
                    if r.status not in ("downloaded", "verified"):
                        missing.setdefault(r.artist, []).append(r.song)
                if missing:
                    write_json_atomic(args.output / "missing_songs.json", missing)
        else:
            results = dl.download_batch(
                songs,
                output_dir=args.output,
                fmt=args.format,
                quality=args.quality,
                skip_existing=retry or args.skip_existing,
                report_formats=None if retry else args.report or None,
            )
            # A cancelled batch or a single retry must never truncate the input list.
            if args.update_json and args.file and not events.stopped.is_set():
                complete = len(results) == sum(map(len, songs.values()))
                if complete and (not retry or events.annotations):
                    for r in results:
                        events.annotations[(r.artist, r.song)] = r.to_dict()
                    update_json_file(args.file, list(events.annotations.values()))
            report_unverified(Console(quiet=True), results, args.output)
            stats = record_retry_queue(args.output, results)
            if stats.get("warning"):
                events.on_warn(stats["warning"])
    except Exception as exc:
        events.messages.put(("error", None, f"{type(exc).__name__} · {exc}"))
    finally:
        events.messages.put(("done", None, None))


def library(args, config, songs):
    state = load_state(args.output, config.STATE_FILE)
    records = {
        tuple(key.split("::", 1)): row for key, row in state["downloads"].items() if "::" in key
    }
    pending = _build_candidates(
        state, args.output, args.format, songs, args.review_only_suspects, migrate=False
    )
    if args.active_review:
        pending = prioritize(pending, config.SELECTION_RULES)
    for candidate in pending:
        if candidate["path"]:
            with suppress(OSError):
                stat = candidate["path"].stat()
                candidate["version"] = (stat.st_size, stat.st_mtime_ns)
    return records, {(c["artist"], c["song"]): c for c in pending}


def feedback(args, config, candidate, accepted):
    path = candidate["path"]
    entry = candidate["entry"]
    key = candidate["key"]
    current = load_state(args.output, config.STATE_FILE)["downloads"].get(key)
    stat = path.stat() if path and path.is_file() else None
    if not stat or (stat.st_size, stat.st_mtime_ns) != candidate.get("version") or current != entry:
        raise ValueError("El archivo o la ficha cambió. Actualiza con F5.")
    save_feedback(config, candidate, accepted)
    fields = dict(
        human_verified=accepted,
        decision_needs_review=not accepted,
        fingerprint_label="manual verify" if accepted else "recording rejected manually",
    )
    if accepted:
        fields.update(status="verified", reviewed_media=f"{platform(entry)}:{media_id(entry)}")
    _update_state(args.output, key, state_filename=config.STATE_FILE, **fields)
    # Preserve the review queue for the rest of the library.
    _regenerate_not_verified(args.output, {}, config.STATE_FILE)


class History:
    """Store only display fields. Never serialize complete source responses or command arguments."""

    FIELDS = set(
        """status matched_title source_title source channel final_candidate_id
        decision_provider decision_probability decision_dimensions decision_failed_gates
        decision_needs_review decision_threshold acceptance_probability fingerprint_label
        fingerprint_verified human_verified stage_ms queue_ms heuristic_score score_breakdown
        heuristic_breakdown duration_seconds album year""".split()
    )

    def __init__(self, folder: Path):
        self.db: sqlite3.Connection | None = None
        self.error = ""
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(folder / ".ytdl-history.sqlite3", timeout=0.2)
            self.db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY, created INTEGER, artist TEXT, song TEXT,
                mode TEXT, status TEXT, detail TEXT)""")
        except (OSError, sqlite3.Error) as e:
            self.disable(e)

    def disable(self, exc):
        self.error = f"Historial no disponible · {exc}"
        self.close()

    def close(self):
        if self.db:
            with suppress(sqlite3.Error):
                self.db.close()
            self.db = None

    def save(self, rows):
        if not self.db or not rows:
            return

        def records():
            for (artist, song), mode, row, candidates in rows:
                item = {k: v for k, v in row.items() if k in self.FIELDS}
                item["candidates"] = candidates[:20]
                detail = json.dumps(item, ensure_ascii=False, default=str)
                detail = re.sub(r'(?i)https?://[^"\s]+', "[enlace]", detail)
                yield (int(time.time()), artist, song, mode, row["status"], detail)

        try:
            with self.db:
                self.db.executemany("INSERT INTO attempts VALUES(NULL,?,?,?,?,?,?)", records())
        except sqlite3.Error as e:
            self.disable(e)

    def recent(self):
        if self.db:
            try:
                return self.db.execute(
                    "SELECT id,created,artist,song,mode,status FROM attempts ORDER BY id DESC LIMIT 2000"
                ).fetchall()
            except sqlite3.Error as e:
                self.disable(e)
        return []

    def detail(self, index):
        if self.db:
            try:
                row = self.db.execute("SELECT detail FROM attempts WHERE id=?", (index,)).fetchone()
                if row:
                    return json.loads(row[0])
            except (ValueError, sqlite3.Error) as e:
                self.disable(e)
        return {}


class Monitor:
    def __init__(self):
        self.gpu = None
        self.cpu = None
        with suppress(ImportError, OSError):
            import psutil

            self.cpu = psutil.cpu_percent
        with suppress(Exception):
            import pynvml as nv

            nv.nvmlInit()
            self.gpu = nv

    def sample(self):
        usage = []
        if self.cpu:
            usage.append(f"CPU {self.cpu():.0f}%")
        if self.gpu:
            nv = self.gpu
            with suppress(Exception):
                device = nv.nvmlDeviceGetHandleByIndex(0)
                usage.append(f"GPU {nv.nvmlDeviceGetUtilizationRates(device).gpu}%")
                mem = nv.nvmlDeviceGetMemoryInfo(device)
                usage.append(f"VRAM {mem.used / 2**30:.1f}/{mem.total / 2**30:.0f} GiB")
        return "   ".join(usage)

    def close(self):
        if self.gpu:
            with suppress(Exception):
                self.gpu.nvmlShutdown()
