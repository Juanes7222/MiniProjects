"""Worker-to-UI messages. Workers never touch widgets or SQLite."""

from __future__ import annotations

import re
import threading
import time
from queue import SimpleQueue
from typing import Any

from ..events import DownloaderEvents
from ..learned import selection_snapshot
from ..adaptive import rejection
from ..matching import media_id
from ..result import DownloadResult
from ..transfer import CAUSES, classify

Pair = tuple[str, str]
_ANSI = re.compile(r"(?:\x1b\[|\x9b)[0-?]*[ -/]*[@-~]")
_HTTP_STATUS = re.compile(r"\b(?:HTTP(?: Error)?[ :]+|status[ =:]+)([45]\d{2})\b", re.I)


def plain(value: Any) -> str:
    text = _ANSI.sub("", str(value))
    return " ".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", " ", text).split())


def failure_code(row):
    """Keep only a safe category in history. Exceptions can contain signed URLs."""
    if row.get("status") != "failed":
        return None
    reason = plain(row.get("reason") or "").lower()
    if reason.startswith("no valid result"):
        return "no_results"
    if "evaluation failed:" in reason:
        return "model_error"
    if "no valid heuristic candidate" in reason or "no compatible recording" in reason:
        return "no_match"
    if "drm protected" in reason:
        return "drm"
    code = classify(reason)
    return code if code in CAUSES else None


def public_track(row):
    """Store only the two public slugs, never a signed media URL."""
    source = row.get("_source") or row.get("source")
    pattern = {
        "bandcamp": r"https://([a-z0-9-]+)\.bandcamp\.com/track/([a-z0-9_-]+)/?",
        "soundcloud": r"https://(?:www\.)?soundcloud\.com/([a-z0-9_-]+)/([a-z0-9_-]+)/?",
    }.get(source)
    if pattern:
        for key in ("webpage_url", "url"):
            page = str(row.get(key) or "").split("?", 1)[0]
            if match := re.fullmatch(pattern, page, re.I | re.ASCII):
                return "/".join(match.groups())
    return None


def snapshot(ranked):
    # Don't retain yt-dlp entries (formats, credentials, thumbnails, etc.).
    return [
        dict(
            title=row.get("title"),
            training=selection_snapshot(row),
            channel=row.get("channel") or row.get("uploader"),
            source=row.get("_source") or row.get("source"),
            public_track=public_track(row),
            album=row.get("album"),
            artist=row.get("artist")
            or ", ".join(
                str(a.get("name") if isinstance(a, dict) else a) for a in (row.get("artists") or [])
            ),
            channel_id=row.get("channel_id"),
            artist_ids=row.get("artist_ids"),
            artists=[
                artist.get("name") if isinstance(artist, dict) else artist
                for artist in row.get("artists") or []
            ],
            recording_id=row.get("recording_id"),
            album_id=row.get("album_id"),
            conflict_with=row.get("_conflict_with"),
            risk_before_release=row.get("_risk_before_release"),
            language=row.get("language"),
            year=row.get("year"),
            edition_risk=row.get("_edition_risk"),
            required_recording=row.get("_required_recording"),
            language_hint=row.get("_language_hint"),
            language_required=row.get("_language_required"),
            provider=row.get("_decision_provider"),
            prompts=row.get("_decision_prompts"),
            comparison=row.get("_decision_comparison"),
            finalist=row.get("_decision_finalist"),
            verdict=row.get("_decision_score"),
            review=rejection(row, 0),
            editions=row.get("_edition_tags"),
            duration=row.get("duration"),
            id=media_id(row),
            score=row.get("_heuristic_score", row.get("_composite_score", score)),
            breakdown=row.get("_heuristic_breakdown") or row.get("_score_breakdown") or breakdown,
            model=row.get("_decision_ranking_score"),
            gates=row.get("_decision_failed_gates"),
            dimensions=row.get("_decision_dimensions"),
            acceptance=row.get("_acceptance_probability"),
        )
        for row, score, breakdown in ranked
    ]


class TerminalEvents(DownloaderEvents):
    def __init__(self):
        self.live_choices = None
        self.messages: SimpleQueue[tuple[str, Pair | None, Any]] = SimpleQueue()
        self._progress: dict[Pair, list] = {}
        self._lock = threading.Lock()
        self.ready = threading.Event()
        self.ready.set()
        self.stopped = threading.Event()
        self.published: set[Pair] = set()
        self.annotations: dict[Pair, dict] = {}
        self.verifying = False

    def stop(self):
        self.stopped.set()
        self.ready.set()

    def admit_song(self, artist, song):
        self.ready.wait()
        if self.stopped.is_set():
            return False
        self.stage(artist, song, "Verificando" if self.verifying else "Preparando")
        return True

    def emit(self, kind, artist, song, data):
        key = (artist, song)
        with self._lock:
            # A new phase ends coalescing. Never move a transfer across a retry.
            self._progress.pop(key, None)
            self.messages.put((kind, key, (time.monotonic(), data)))

    def stage(self, artist, song, label):
        self.emit("stage", artist, song, label)

    def on_worker_pools(self, caps, total, admission=None):
        self.messages.put(("pools", None, (caps, total, admission)))

    def on_worker_stage(self, artist, song, name, state="running"):
        self.emit("worker", artist, song, (name, state))

    def on_search_sources(self, artist, song, names):
        self.emit("sources", artist, song, tuple(names))

    def on_session_start(self, total, is_verify=False):
        self.published.clear()
        self.verifying = is_verify

    def on_search_start(self, artist, song, source):
        self.stage(artist, song, "Buscando")

    def on_inference_start(self, artist, song, provider):
        self.stage(artist, song, f"IA · {provider}")

    def on_candidates_scored(self, artist, song, ranked):
        self.emit("candidates", artist, song, snapshot(ranked))

    def on_verification_status(self, artist, song, score, score_label, fp_label):
        self.stage(artist, song, "Verificando")

    def on_fingerprint_start(self, artist, song, seconds):
        self.stage(artist, song, "Huella")

    def on_fingerprint_result(self, artist, song, verified, confidence, matched_title):
        self.stage(artist, song, "Huella válida" if verified else "Sin confirmar")

    def on_download_start(self, artist, song, url):
        self.stage(artist, song, "Descargando")

    def on_network(self, update):
        self.messages.put(("network", None, update))

    def on_network_wait(self, artist, song, source):
        self.emit("net_wait", artist, song, source)

    def on_deferred(self, artist, song, cause):
        self.emit("deferred", artist, song, cause)

    def on_partial_resume(self, artist, song, offset):
        self.emit("resumed", artist, song, offset)

    def on_download_progress(self, artist, song, percent, speed_bps, downloaded_bytes, total_bytes):
        key = (artist, song)
        sample = (time.monotonic(), percent or 0, speed_bps or 0, downloaded_bytes, total_bytes)
        with self._lock:
            if key in self._progress:
                self._progress[key][0] = sample
            else:
                self._progress[key] = [sample]
                self.messages.put(("progress", key, self._progress[key]))

    def read_progress(self, key, packet):
        with self._lock:
            if self._progress.get(key) is packet:
                del self._progress[key]
            return packet[0]

    def take_progress(self):
        with self._lock:
            updates, self._progress = self._progress, {}
        return {k: packet[0][1:3] for k, packet in updates.items()}

    def on_download_resume(self, artist, song):
        self.stage(artist, song, "Descargando")

    def on_download_retry(self, artist, song, attempt, max_attempts, error, wait_seconds):
        # Keep raw exceptions (which can contain signed URLs) out of the UI.
        code = _HTTP_STATUS.search(plain(error))
        reason = code[1] if code else ""
        cause = "HTTP " + reason if reason else CAUSES.get(classify(error), "Error de descarga")
        self.emit("retry", artist, song, (attempt, max_attempts, cause, wait_seconds))

    def on_post_check_summary(
        self, artist, song, dur_ok, actual_dur, silence_ratio, silence_checked=True
    ):
        self.stage(artist, song, "Posproceso")

    def on_info(self, message):
        self.messages.put(("info", None, plain(message)))

    def on_warn(self, message):
        self.messages.put(("warn", None, plain(message)))

    def on_disk_full(self):
        self.on_warn("Disco lleno")

    def on_result(self, result: DownloadResult):
        key = (result.artist, result.song)
        with self._lock:
            self.published.add(key)
            self._progress.pop(key, None)
        data = result.to_dict()
        if result.selection_method == "manual" and result.status == "verified":
            data["human_verified"] = True
        self.messages.put(("result", key, (time.monotonic(), data)))

    def on_session_complete(self, results, elapsed):
        # Verification returns cached hits without a per-item callback.
        for result in results:
            if (result.artist, result.song) not in self.published:
                self.on_result(result)
