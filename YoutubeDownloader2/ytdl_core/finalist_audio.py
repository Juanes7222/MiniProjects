"""Bounded, local comparison of two competing publications."""

from __future__ import annotations

import re
import tempfile
import time
from pathlib import Path

from .audio_match import compare_files
from .matching import guest, media_id, norm, platform


def compatible(left, right):
    if any(
        not r.get("_main_title")
        or not r.get("duration")
        or r.get("_confirmed")
        or r.get("_role_risk")
        or r.get("_language_required")
        or r.get("_required_recording")
        or r.get("_review_reason")
        or r.get("_risk_before_release", r.get("_edition_risk"))
        or r.get("_credit_conflict")
        for r in (left, right)
    ):
        return False
    return (
        left["_main_title"] == right["_main_title"]
        and guest(left["title"]) == guest(right["title"])
        and media_id(left) != media_id(right)
        and abs(float(left["duration"]) - float(right["duration"])) <= 5
        and set(left.get("_edition_tags", [])) == set(right.get("_edition_tags", []))
        and not any(
            left.get(k) and right.get(k) and left[k] != right[k]
            for k in ("artist_ids", "recording_id", "language")
        )
        and not (
            left.get("artists")
            and right.get("artists")
            and [norm(n) for n in left["artists"]] != [norm(n) for n in right["artists"]]
        )
    )


def strong_match(report):
    """A shared short introduction cannot settle a release dispute."""
    windows = report.get("windows", [])
    return bool(
        report.get("verdict") == "match"
        and report.get("overlap_seconds", 0) >= 55
        and report.get("coverage", 0) >= 0.8
        and len(windows) >= 4
        and report.get("matching", 0) * 10 >= 9 * len(windows)
        and windows[0] is not None
        and windows[-1] is not None
        and max(windows[0], windows[-1]) <= 0.15
    )


def sample_pair(pair, read_clip, stop):
    """Only construct platform URLs from IDs. Never accept a result's file path."""
    from .fingerprint import find_fpcalc

    if not find_fpcalc() or any(
        platform(r) != "youtube" or not re.fullmatch(r"[A-Za-z0-9_-]{11}", media_id(r))
        for r in pair
    ):
        return {"verdict": "unavailable"}
    with tempfile.TemporaryDirectory(prefix="ytdl-finalists-") as temp:
        paths = []
        for row in pair:
            if stop.is_set():
                return {"verdict": "cancelled"}
            path = read_clip("https://www.youtube.com/watch?v=" + media_id(row), Path(temp))
            if not path:
                return {"verdict": "unavailable"}
            paths.append(path)
        if stop.is_set():
            return {"verdict": "cancelled"}
        return compare_files(*paths, cache=False)


def comparator(download, result, stop):
    """One optional audio check per search. Never send files or fingerprints to a model."""
    from .downloader import download_partial

    def clip(url, folder):
        with download._fp_semaphore:
            if stop.is_set():
                return None
            return download_partial(
                url,
                folder,
                download.events,
                download.cookies_browser,
                download.cookies_file,
                download.proxy,
                download.config,
            )

    def compare(left, right):
        if "finalist_audio" in result.selection_trace or not compatible(left, right):
            return "unavailable"
        start = time.monotonic()
        try:
            evidence = sample_pair((left, right), clip, stop)
        except Exception as exc:
            download.events.on_warn(f"Comparación de audio no disponible: {exc}")
            evidence = {"verdict": "unavailable"}
        result.stage_ms["finalist_audio"] = round((time.monotonic() - start) * 1000, 2)
        verdict = evidence["verdict"]
        if verdict == "match" and not strong_match(evidence):
            verdict = "uncertain"
        result.selection_trace["finalist_audio"] = dict(
            evidence, decision=verdict, ids=[media_id(left), media_id(right)]
        )
        return verdict

    return compare
