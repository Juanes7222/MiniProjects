"""Terminal session operations and local, replayable decision history."""

from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from copy import deepcopy
from dataclasses import dataclass
from contextlib import suppress
from pathlib import Path

from rich.console import Console

from ..active_review import prioritize
from ..editions import unresolved
from ..json_io import write_json_atomic
from ..library_audit import audit_entries
from ..matching import media_id, platform, rule_key
from ..playlist import playlist_entry, saved_recording
from ..reports import export_report, update_json_file
from ..retry_queue import record_retry_queue
from ..state import load_state, save_state
from . import report_unverified
from .dry_run import preview_search
from .review_status import reviewed_entry
from .review import (
    _build_candidates,
    _feedback_lock,
    _regenerate_not_verified,
    _save_feedback,
    _update_state,
)


def run_batch(args, config, dl, events, songs, retry=False):
    try:
        if args.dry_run:
            for artist, titles in songs.items():
                for song in titles:
                    if not events.admit_song(artist, song):
                        return
                    events.on_search_start(artist, song, "")
                    try:
                        trace: dict = {}
                        found, ranked, notes = preview_search(artist, song, args, config, trace)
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
                        data["selection_trace"] = trace
                    except Exception as error:
                        data = dict(status="failed", reason=str(error))
                    events.emit("result", artist, song, data)
        elif args.verify:
            results = dl.verify_library(songs, args.output, args.format)
            if not events.stopped.is_set():
                if args.report:
                    export_report([r.to_dict() for r in results], args.output, args.report)
                missing: dict[str, list[str | dict]] = {}
                for r in results:
                    if r.status not in ("downloaded", "verified"):
                        missing.setdefault(r.artist, []).append(
                            playlist_entry(config.SELECTION_RULES, r.artist, r.song)
                        )
                if missing:
                    write_json_atomic(args.output / "missing_songs.json", missing)
        else:
            from .live_choices import LiveChoices

            events.live_choices = LiveChoices(args, config, events)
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
            # A choice from History may resolve a failure outside the resumed
            # input. Include it in library reports, never in the input file.
            reported = {"::".join((r.artist, r.song)) for r in results}
            results = [
                *results,
                *(
                    result
                    for key, result in events.live_choices.completed.items()
                    if key not in reported
                ),
            ]
            if any(r.status == "verified" and r.selection_method == "manual" for r in results):
                _regenerate_not_verified(args.output, {}, config.STATE_FILE)
            else:
                report_unverified(Console(quiet=True), results, args.output)
            stats = record_retry_queue(args.output, results, rules=config.SELECTION_RULES)
            if stats.get("warning"):
                events.on_warn(stats["warning"])
    except Exception as exc:
        events.messages.put(("error", None, f"{type(exc).__name__} · {exc}"))
    finally:
        events.messages.put(("done", None, None))


def library(args, config, songs, *, entries=None, history=None):
    if entries is None:
        entries = load_state(args.output, config.STATE_FILE)["downloads"]
    records = {}
    state = {"downloads": {}}
    for key, entry in entries.items():
        if "::" in key:
            pair = tuple(key.split("::", 1))
            row = reviewed_entry(entry, pair, config.SELECTION_RULES, history or {})
            records[pair] = state["downloads"][key] = row
    pending = _build_candidates(
        state,
        args.output,
        args.format,
        songs,
        args.review_only_suspects,
        migrate=False,
        audit=audit_entries(state, config.SELECTION_RULES),
    )
    if args.active_review:
        pending = prioritize(pending, config.SELECTION_RULES)
        pending.sort(key=lambda candidate: not candidate["suspect"])
    for candidate in pending:
        # Feedback compares the snapshot to disk before changing anything.
        candidate["entry"] = entries[candidate["key"]]
        if candidate["path"]:
            with suppress(OSError):
                stat = candidate["path"].stat()
                candidate["version"] = (stat.st_size, stat.st_mtime_ns)
    return records, {(c["artist"], c["song"]): c for c in pending}


def _remove_last_feedback(log, offset, event):
    # A second session may have appended labels since this review.
    expected = (json.dumps(event, ensure_ascii=False) + os.linesep).encode("utf8")
    with log.open("r+b") as stream:
        stream.seek(offset)
        if stream.read(len(expected) + 1) != expected:
            raise ValueError("El registro de calibración cambió. No se puede deshacer.")
        stream.truncate(offset)


@dataclass
class ReviewUndo:
    candidate: dict
    after: dict
    rules_before: dict
    rules_after: dict
    runtime_rule: dict | None
    log_size: int | None

    def restore(self, args, config):
        cand = self.candidate
        path = Path(config.SELECTION_RULES_PATH)
        key = cand["key"]
        normalized = rule_key(cand["artist"], cand["song"])
        with _feedback_lock:
            state = load_state(args.output, config.STATE_FILE)
            stat = cand["path"].stat()
            if (
                state["downloads"].get(key) != self.after
                or (stat.st_size, stat.st_mtime_ns) != cand["version"]
                or json.loads(path.read_text(encoding="utf-8-sig")) != self.rules_after
            ):
                raise ValueError(
                    "El archivo, la ficha o las reglas cambiaron. No se puede deshacer."
                )
            log = Path(config.DECISION_CALIBRATION_LOG)
            write_json_atomic(path, self.rules_before)
            state["downloads"][key] = cand["entry"]
            try:
                save_state(state, args.output, config.STATE_FILE)
                if self.log_size is not None:
                    _remove_last_feedback(
                        log, self.log_size, config.SELECTION_RULES[normalized]["history"][-1]
                    )
            except (OSError, ValueError):
                write_json_atomic(path, self.rules_after)
                state["downloads"][key] = self.after
                save_state(state, args.output, config.STATE_FILE)
                raise
            if self.runtime_rule is None:
                config.SELECTION_RULES.pop(normalized, None)
            else:
                config.SELECTION_RULES[normalized] = self.runtime_rule
            _regenerate_not_verified(args.output, {}, config.STATE_FILE)


def feedback(args, config, candidate, accepted):
    with _feedback_lock:
        return _feedback(args, config, candidate, accepted)


def _feedback(args, config, candidate, accepted):
    path = candidate["path"]
    entry = candidate["entry"]
    key = candidate["key"]
    current = load_state(args.output, config.STATE_FILE)["downloads"].get(key)
    stat = path.stat() if path and path.is_file() else None
    if not stat or (stat.st_size, stat.st_mtime_ns) != candidate.get("version") or current != entry:
        raise ValueError("El archivo o la ficha cambió. Actualiza con F5.")
    rules = Path(config.SELECTION_RULES_PATH)
    before = json.loads(rules.read_text(encoding="utf-8-sig")) if rules.is_file() else {}
    normalized = rule_key(candidate["artist"], candidate["song"])
    runtime = deepcopy(config.SELECTION_RULES.get(normalized))
    log = Path(config.DECISION_CALIBRATION_LOG)
    size = log.stat().st_size if log.is_file() else 0
    _save_feedback(config, candidate, accepted)
    logged = size if log.is_file() and log.stat().st_size > size else None
    fields = dict(
        human_verified=accepted,
        decision_needs_review=not accepted,
        fingerprint_label="manual verify" if accepted else "recording rejected manually",
    )
    if accepted:
        fields.update(status="verified", reviewed_media=f"{platform(entry)}:{media_id(entry)}")
    after = json.loads(rules.read_text(encoding="utf-8-sig"))
    try:
        _update_state(args.output, key, state_filename=config.STATE_FILE, **fields)
    except OSError:
        write_json_atomic(rules, before)
        if logged is not None:
            _remove_last_feedback(log, logged, config.SELECTION_RULES[normalized]["history"][-1])
        if runtime is None:
            config.SELECTION_RULES.pop(normalized, None)
        else:
            config.SELECTION_RULES[normalized] = runtime
        raise
    # Preserve the review queue for the rest of the library.
    _regenerate_not_verified(args.output, {}, config.STATE_FILE)
    return ReviewUndo(candidate, dict(entry, **fields), before, after, runtime, logged)


class History:
    """Store only display fields. Never serialize complete source responses or command arguments."""

    FIELDS = set(
        """status failure_code matched_title source_title source channel final_candidate_id selection_trace
        decision_provider decision_probability decision_dimensions decision_failed_gates
        decision_needs_review decision_threshold acceptance_probability fingerprint_label
        fingerprint_verified human_verified stage_ms queue_ms heuristic_score score_breakdown audio_evidence
        heuristic_breakdown duration_seconds album year""".split()
    )

    def __init__(self, folder: Path):
        self.db: sqlite3.Connection | None = None
        self.error = ""
        self.batch = ""
        self.owner = uuid.uuid4().hex
        self.busy_changes: set[tuple[str, str]] = set()
        try:
            folder.mkdir(parents=True, exist_ok=True)
            self.db = sqlite3.connect(folder / ".ytdl-history.sqlite3", timeout=0.2)
            self.db.execute("""CREATE TABLE IF NOT EXISTS attempts (
                id INTEGER PRIMARY KEY, created INTEGER, artist TEXT, song TEXT,
                mode TEXT, status TEXT, detail TEXT)""")
            self.db.executescript("""
                PRAGMA foreign_keys = ON;
                CREATE TABLE IF NOT EXISTS preferences (name TEXT PRIMARY KEY, value TEXT);
                CREATE TABLE IF NOT EXISTS review_downloads (
                    token TEXT PRIMARY KEY, artist TEXT NOT NULL, song TEXT NOT NULL,
                    payload TEXT NOT NULL, owner TEXT, pid INTEGER, UNIQUE(artist,song));
                CREATE TABLE IF NOT EXISTS remaining (
                    batch TEXT, artist TEXT, song TEXT, pid INTEGER, fmt TEXT,
                    PRIMARY KEY(batch,artist,song));
                CREATE TABLE IF NOT EXISTS remaining_recordings (
                    batch TEXT, artist TEXT, song TEXT, fields TEXT NOT NULL,
                    PRIMARY KEY(batch,artist,song),
                    FOREIGN KEY(batch,artist,song) REFERENCES remaining(batch,artist,song)
                        ON DELETE CASCADE);
                CREATE INDEX IF NOT EXISTS by_song ON attempts(artist,song,id);
            """)
        except (OSError, sqlite3.Error) as e:
            self.disable(e)

    def disable(self, exc):
        self.error = f"Historial no disponible · {exc}"
        self.close()

    def close(self):
        if self.db:
            with suppress(sqlite3.Error), self.db:
                self.db.execute(
                    "UPDATE review_downloads SET owner=NULL,pid=NULL WHERE owner=?", (self.owner,)
                )
            if self.batch:
                with suppress(sqlite3.Error), self.db:
                    self.db.execute("UPDATE remaining SET pid=0 WHERE batch=?", (self.batch,))
            with suppress(sqlite3.Error):
                self.db.close()
            self.db = None

    def reserve_change(self, job, payload):
        if not self.db:
            raise ValueError("Historial no disponible. No se pudo guardar la elección.")
        try:
            with self.db:
                self.db.execute(
                    "INSERT INTO review_downloads VALUES(?,?,?,?,?,?)",
                    (job.token, *job.pair, payload, self.owner, os.getpid()),
                )
        except sqlite3.IntegrityError as exc:
            raise ValueError("Esta canción ya tiene un cambio pendiente en otra sesión.") from exc
        except sqlite3.Error as exc:
            raise ValueError("No se pudo guardar la elección. Vuelve a intentarlo.") from exc

    def claim_changes(self):
        """Only one dashboard may resume each selection, even after a hard exit."""
        import psutil

        if not self.db:
            return []
        jobs = []
        with self.db:
            rows = self.db.execute(
                "SELECT token,artist,song,payload,pid FROM review_downloads ORDER BY rowid"
            ).fetchall()
            for token, artist, song, payload, pid in rows:
                if pid and psutil.pid_exists(pid):
                    self.busy_changes.add((artist, song))
                    continue
                claimed = self.db.execute(
                    "UPDATE review_downloads SET owner=?,pid=? WHERE token=? AND pid IS ?",
                    (self.owner, os.getpid(), token, pid),
                )
                if claimed.rowcount:
                    jobs.append((token, (artist, song), payload))
                else:
                    self.busy_changes.add((artist, song))
        return jobs

    def finish_change(self, token):
        if self.db:
            with self.db:
                self.db.execute(
                    "DELETE FROM review_downloads WHERE token=? AND owner=?", (token, self.owner)
                )

    def preference(self, name, value=None):
        if self.db:
            try:
                if value is not None:
                    with self.db:
                        self.db.execute(
                            "INSERT OR REPLACE INTO preferences VALUES(?,?)",
                            (name, json.dumps(value)),
                        )
                item = self.db.execute(
                    "SELECT value FROM preferences WHERE name=?", (name,)
                ).fetchone()
                if item:
                    return json.loads(item[0])
            except (sqlite3.Error, ValueError) as error:
                self.disable(error)
        return None

    def begin(self, pairs, fmt, resume=None, rules=None, reserved=()):
        if not self.db:
            if resume:
                raise ValueError("Historial inaccesible")
            return
        token = resume or uuid.uuid4().hex
        try:
            with self.db:
                if resume:
                    current = self.db.execute(
                        "UPDATE remaining SET pid=? WHERE batch=? AND pid=?",
                        (os.getpid(), resume[0], resume[1]),
                    )
                    if current.rowcount != len(pairs):
                        raise ValueError("La sesión cambió o ya está en uso.")
                    token = resume[0]
                else:
                    self.db.executemany(
                        "INSERT INTO remaining VALUES(?,?,?,?,?)",
                        ((token, a, s, os.getpid(), fmt) for a, s in pairs),
                    )
                    self.db.executemany(
                        "INSERT INTO remaining_recordings VALUES(?,?,?,?)",
                        (
                            (token, artist, song, json.dumps(fields))
                            for artist, song in pairs
                            if (fields := saved_recording(rules or {}, artist, song))
                        ),
                    )
                self.db.executemany(
                    "DELETE FROM remaining WHERE batch=? AND artist=? AND song=?",
                    ((token, *pair) for pair in reserved),
                )
            self.batch = token
        except sqlite3.Error as error:
            self.disable(error)
            if resume:
                raise ValueError("No se pudo recuperar la cola.") from error

    def unfinished(self):
        import psutil

        if self.db:
            for batch, pid, fmt in self.db.execute(
                "SELECT batch,pid,fmt FROM remaining GROUP BY batch,pid,fmt ORDER BY max(rowid) DESC"
            ):
                if pid and psutil.pid_exists(pid):
                    continue
                items: dict[str, list[str | dict]] = {}
                for artist, song, fields in self.db.execute(
                    """SELECT r.artist, r.song, m.fields FROM remaining r
                       LEFT JOIN remaining_recordings m USING (batch, artist, song)
                       WHERE r.batch=? ORDER BY r.rowid""",
                    (batch,),
                ):
                    items.setdefault(artist, []).append(
                        dict(json.loads(fields), title=song) if fields else song
                    )
                return (batch, pid), fmt, items
        return None

    def save(self, rows, *, change=None):
        if not self.db or not rows:
            return

        def records():
            for (artist, song), mode, row, candidates in rows:
                item = {k: v for k, v in row.items() if k in self.FIELDS}
                kept = candidates[:20]
                selected = row.get("final_candidate_id")
                if selected and not any(r.get("id") == selected for r in kept):
                    chosen = next((r for r in candidates[20:] if r.get("id") == selected), None)
                    if chosen:
                        kept[-1] = chosen
                item["candidates"] = kept
                detail = json.dumps(item, ensure_ascii=False, default=str)
                detail = re.sub(r'(?i)https?://[^"\s]+', "[enlace]", detail)
                yield (int(time.time()), artist, song, mode, row["status"], detail)

        try:
            with self.db:
                self.db.executemany("INSERT INTO attempts VALUES(NULL,?,?,?,?,?,?)", records())
                if change:
                    self.db.execute(
                        "DELETE FROM review_downloads WHERE token=? AND owner=?",
                        (change, self.owner),
                    )
                if self.batch:
                    self.db.executemany(
                        "DELETE FROM remaining WHERE batch=? AND artist=? AND song=?",
                        ((self.batch, *pair) for pair, mode, _, _ in rows if mode == "Descarga"),
                    )
        except sqlite3.Error as e:
            self.disable(e)

    def choices(self, pair):
        if self.db:
            try:
                rows = self.db.execute(
                    "SELECT id FROM attempts WHERE artist=? AND song=? ORDER BY id DESC", pair
                )
                for (index,) in rows:
                    choices = self.detail(index).get("candidates")
                    if choices:
                        return choices
            except sqlite3.Error as e:
                self.disable(e)
        return []

    def recent(self):
        if self.db:
            try:
                return self.db.execute(
                    "SELECT id,created,artist,song,mode,status FROM attempts ORDER BY id DESC LIMIT 2000"
                ).fetchall()
            except sqlite3.Error as e:
                self.disable(e)
        return []

    def manual_choices(self):
        """Use explicit, completed choices even outside the recent activity window."""
        choices = {}
        if self.db:
            try:
                rows = self.db.execute(
                    """SELECT artist,song,status,detail FROM attempts
                       WHERE mode IN ('Selección','Reemplazo','Aceptación','Rechazo','Deshacer')
                       ORDER BY id"""
                )
                for artist, song, status, detail in rows:
                    if status == "failed":
                        continue
                    key = rule_key(artist, song)
                    choices.pop(key, None)
                    try:
                        row = json.loads(detail)
                    except (ValueError, TypeError):
                        continue
                    if (
                        isinstance(row, dict)
                        and status == "verified"
                        and row.get("human_verified")
                        and row.get("final_candidate_id")
                        and row.get("source")
                    ):
                        choices[key] = f"{platform(row)}:{media_id(row)}"
            except sqlite3.Error as exc:
                self.disable(exc)
        return choices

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
            self.ram = psutil.virtual_memory
        with suppress(Exception):
            import pynvml as nv

            nv.nvmlInit()
            self.gpu = nv

    def sample(self):
        usage = []
        if self.cpu:
            usage.append(f"CPU {self.cpu():.0f}%   RAM {self.ram().percent:.0f}%")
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
