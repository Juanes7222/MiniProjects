"""
MusicDownloader — the library-facing core class.

This module contains NO Rich / CLI code. All user-facing output is delegated
to the DownloaderEvents instance supplied at construction time.
"""

from __future__ import annotations

import concurrent.futures
import json
import os
import re
from collections import Counter
from dataclasses import dataclass, field
import threading
import time
from uuid import uuid4
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

import yt_dlp
from rapidfuzz import fuzz

from .channels import ChannelTrust, channel_url_for
from .config import Config
from .recording import VERSION as RECORDING_CONTRACT
from .question_evidence import needs_model_review
from .decision_questions import (
    HARD_REJECT_SCORE,
    QUESTION_CONTRACT_VERSION,
    provenance_signal,
)
from .downloader import download_partial, execute_download
from .transfer import CAUSES, TransferControl, classify
from .events import DownloaderEvents
from .fingerprint import (
    AcoustIDCircuitBreaker,
    FingerprintCache,
    FingerprintVerdict,
    configure_fpcalc,
    release_fingerprint_slot,
    verify_fingerprint,
)
from .decider import DeciderClassifier
from .jev import JevClassifier, JevEvaluationError
from .kev import KevClassifier
from .matching import (
    compatible_title,
    credit_match,
    media_id,
    platform,
    playlist_release_conflict,
    rule_key,
)
from .metadata import CatalogContext, fetch_itunes_reference, fetch_musicbrainz
from .pipeline import StagePipeline
from .post_checks import check_duration, check_silence, embed_and_verify
from .reports import export_report, update_json_file
from .result import DownloadResult
from .search import search_all_sources, select_best_result
from .state import has_local_file, load_state, merge_state_detail, save_state, state_detail
from .statewriter import CoalescingStateWriter
from .utils import (
    apply_delay,
    compute_file_hash,
    file_matches_hash,
    migrate_legacy_audio_path,
    normalize_title,
    sanitize_filename,
    strip_featuring,
)
from .verifier import verify_library as _verify_library
from .ytdlp_options import build_ytdlp_base_opts, make_progress_hook, resolve_downloaded_file


def _resolve_stage_workers(configured: int, fallback: int) -> int:
    """Auto-size a pipeline stage when the config leaves it at 0."""
    return max(1, int(configured) if configured else fallback)


def _build_decision_classifier(
    *,
    provider: str,
    threshold: float,
    gate_floor: float | None,
    gate_floors: dict[str, float],
    stable_spread: float,
    max_candidates: int,
    timeout_seconds: int,
    max_in_flight: int,
    failure_threshold: int,
    max_questions: int,
    eval_headroom: int,
    kev_url: str,
    kev_model: str,
    decider_url: str,
    decider_model: str | None,
    provided: dict[str, object],
) -> object | None:
    """The classifier for the selected provider, or None for the heuristic.

    A table rather than a chain of nested conditionals. This used to be one
    expression with a provider's "or" nested inside another's branch, which made
    it possible to read ``kev_classifier or (... if use_kev else jev ...)`` as
    "the kev classifier, else the jev one" when the ``use_kev`` guard was really
    deciding whether the kev branch existed at all. Adding a third provider to
    that shape would have made it worse, not better.

    Every provider gets the same budget, timeout and question cap. Jev used to be
    constructed without several of them and silently fell back to its own
    defaults, so ``--decision-questions`` and ``--decision-in-flight`` did not
    apply to it while appearing to.
    """
    supplied = provided.get(provider)
    if supplied is not None:
        return supplied
    shared: dict[str, Any] = {
        "threshold": threshold,
        "gate_floor": gate_floor,
        "gate_floors": gate_floors,
        "stable_spread": stable_spread,
        "max_candidates": max_candidates,
        "timeout_seconds": timeout_seconds,
        "max_in_flight": max_in_flight,
        "failure_threshold": failure_threshold,
        "max_questions": max_questions,
        "eval_headroom": eval_headroom,
    }
    if provider == "kev":
        return KevClassifier(url=kev_url, model=kev_model, **shared)
    if provider == "decider":
        return DeciderClassifier(url=decider_url, model=decider_model, **shared)
    if provider == "jev":
        return JevClassifier(**shared)
    return None


@dataclass
class _SongJob:
    """One song's state, carried through the pipeline stages.

    The stages of a song are the same code whether they run back-to-back (the
    single-song path) or spread across the pipeline's queues (the batch path).
    Splitting the work into stages and threading this object through them means
    there is one implementation of "download a song", not two that drift apart.
    """

    artist: str
    song: str
    output_dir: Path
    fmt: str
    quality: str
    skip_existing: bool
    state: dict
    state_lock: threading.Lock
    stop_event: threading.Event
    seen: set
    seen_lock: threading.Lock
    artist_counts: dict

    result: DownloadResult = field(init=False)
    queued_at: float = field(default_factory=time.monotonic)
    key: str = field(init=False)
    safe_a: str = field(init=False)
    safe_s: str = field(init=False)

    mb: Optional[dict] = None
    best: Optional[dict] = None
    ranked: list = field(default_factory=list)
    src: Optional[str] = None
    url: str = ""
    dur_s: int = 0
    dl_file: Optional[Path] = None
    retry_url: str = ""
    waiting_retry: bool = False

    def __post_init__(self) -> None:
        self.result = DownloadResult(artist=self.artist, song=self.song)
        self.key = f"{self.artist}::{self.song}"
        self.safe_a = sanitize_filename(self.artist)
        self.safe_s = sanitize_filename(self.song)


class MusicDownloader:
    def __init__(
        self,
        config=None,
        events=None,
        acoustid_key=None,
        force_fingerprint=False,
        skip_fingerprint=False,
        require_fingerprint=False,
        no_silence_check=False,
        score_threshold=None,
        sources=None,
        workers=2,
        delay=(2.0, 5.0),
        max_results=5,
        fuzzy_threshold=65,
        max_duration=None,
        min_duration=None,
        musicbrainz=False,
        cookies_browser=None,
        cookies_file=None,
        proxy=None,
        use_jev=False,
        use_kev=False,
        use_decider=False,
        decision_threshold=None,
        decision_runs=None,
        jev_classifier=None,
        kev_classifier=None,
        decider_classifier=None,
        kev_url="http://127.0.0.1:8009",
        kev_model="kev-latest",
        decider_url="http://127.0.0.1:8010",
        decider_model=None,
        channel_search=True,
    ):
        if require_fingerprint and not acoustid_key:
            raise ValueError("Strict fingerprint verification requires an AcoustID key")
        if require_fingerprint and skip_fingerprint:
            raise ValueError("Strict fingerprint verification cannot be skipped")
        fpcalc_path = configure_fpcalc()
        fpcalc_available = fpcalc_path is not None
        if require_fingerprint and not fpcalc_available:
            raise RuntimeError(
                "Strict fingerprint verification requires fpcalc (Chromaprint). "
                "Install libchromaprint-tools, or point fpcalc onto PATH."
            )
        # Argparse already makes these mutually exclusive; this is the guard for
        # a caller constructing the downloader directly.
        if sum((bool(use_jev), bool(use_kev), bool(use_decider))) > 1:
            raise ValueError("Jev, Kev and Decider cannot be enabled at the same time")

        injected = {
            name: classifier
            for name, classifier in (
                ("jev", jev_classifier),
                ("kev", kev_classifier),
                ("decider", decider_classifier),
            )
            if classifier is not None
        }
        # An injected classifier *is* the provider selection. A caller that builds
        # its own -- a test, or anything embedding the downloader -- should not also
        # have to pass the matching boolean, because the alternative is a report
        # and a persisted state row that both say "heuristic" while a decision model
        # was in fact choosing every candidate.
        if len(injected) > 1:
            raise ValueError(
                "Only one decision classifier can be provided, got: "
                + ", ".join(sorted(injected))
            )
        if not (use_jev or use_kev or use_decider) and injected:
            only = next(iter(injected))
            use_jev, use_kev, use_decider = only == "jev", only == "kev", only == "decider"

        self.config = config or Config()
        self.events = events or DownloaderEvents()
        self.acoustid_key = acoustid_key
        self.force_fingerprint = force_fingerprint
        self.skip_fingerprint = skip_fingerprint
        self.require_fingerprint = require_fingerprint
        self.no_silence_check = no_silence_check
        self.score_threshold = (
            score_threshold if score_threshold is not None else self.config.SCORE_THRESHOLD_REJECT
        )
        self.sources = list(sources) if sources is not None else list(self.config.DEFAULT_SOURCES)
        self.workers = max(1, min(workers, self.config.MAX_WORKERS))
        self.delay = delay
        self.max_results = max_results
        self.fuzzy_threshold = fuzzy_threshold
        self.max_duration = (
            max_duration if max_duration is not None else self.config.MAX_DURATION_SECONDS
        )
        self.max_duration_explicit = max_duration is not None
        self.min_duration = (
            min_duration if min_duration is not None else self.config.MIN_DURATION_SECONDS
        )
        self.min_duration_explicit = min_duration is not None
        self.musicbrainz = musicbrainz
        self.cookies_browser = cookies_browser
        self.cookies_file = cookies_file
        self.proxy = proxy
        self.use_jev = use_jev
        self.use_kev = use_kev
        self.use_decider = use_decider
        self.decision_provider = (
            "kev" if use_kev else "jev" if use_jev else "decider" if use_decider else "heuristic"
        )
        # One threshold and one run count for whichever model is in use. These
        # used to be a pair per provider (jev_threshold/kev_threshold,
        # jev_runs/kev_runs) that only ever differed by which flag the operator
        # happened to type. Every provider is scored by the same questions
        # against the same gate floor, so a per-provider copy of these two
        # numbers was a second thing to keep in sync and bought nothing.
        self.decision_threshold = (
            decision_threshold
            if decision_threshold is not None
            else self.config.DECISION_DEFAULT_THRESHOLD
        )
        self.decision_runs = (
            decision_runs if decision_runs is not None else self.config.DECISION_DEFAULT_RUNS
        )
        stable_spread = float(self.config.DECISION_STABLE_SPREAD)
        max_candidates = int(self.config.DECISION_MAX_CANDIDATES)
        self.decision_classifier = _build_decision_classifier(
            provider=self.decision_provider,
            threshold=self.decision_threshold,
            gate_floor=None,
            gate_floors={
                key: float(value)
                for key, value in (self.config.DECISION_GATE_FLOORS or {}).items()
            },
            stable_spread=stable_spread,
            max_candidates=max_candidates,
            timeout_seconds=self.config.DECISION_TIMEOUT_SECONDS,
            max_in_flight=self.config.DECISION_MAX_IN_FLIGHT,
            failure_threshold=self.config.DECISION_FAILURE_THRESHOLD,
            max_questions=self.config.DECISION_MAX_QUESTIONS,
            eval_headroom=self.config.DECISION_HEADROOM,
            kev_url=kev_url,
            kev_model=kev_model,
            decider_url=decider_url,
            decider_model=decider_model,
            provided=injected,
        )
        self.fpcalc_available = fpcalc_available
        self.channel_search = channel_search
        # Rebuilt from disk at the start of every run; see _load_channel_trust.
        self.channel_trust = ChannelTrust(self.config)
        # Bounds how many 90-second partials may be in flight at once. Sized so
        # the AcoustID budget, not this semaphore, is what throttles the run:
        # three concurrent partials at a few seconds each reaches well under the
        # three-per-second ceiling, so the old value of 3 was the real limit and
        # the published rate limit was never the constraint it appeared to be.
        self._fp_semaphore = threading.Semaphore(
            max(1, int(self.config.FP_CONCURRENCY))
        )
        self._circuit_breaker = AcoustIDCircuitBreaker(cooldown_seconds=60.0)
        self._selection_lock = threading.Lock()
        # One JSONL append per song for DECISION_CALIBRATION_LOG, from every worker.
        self._calibration_lock = threading.Lock()
        self._calibration_warned = False
        # Remembers AcoustID verdicts across runs and coalesces concurrent
        # duplicate checks within one.
        self._fingerprint_cache = FingerprintCache(self.config)
        # Answers every song of an artist from one release tracklist instead of
        # one MusicBrainz search per song.
        self._catalog = CatalogContext(self.config, musicbrainz=self.musicbrainz)
        # Injected by download_batch so a batch's stages do not each build their
        # own pool. None keeps the single-song path pool-free.
        self._search_executor: Optional[concurrent.futures.ThreadPoolExecutor] = None
        self._alternate_pool: Optional[concurrent.futures.ThreadPoolExecutor] = None
        # Fire-and-forget album warm-up; see _prime_catalogs.
        self._catalog_pool: Optional[concurrent.futures.ThreadPoolExecutor] = None
        # Set by download_batch so persist() coalesces onto a background writer
        # instead of rewriting the whole file under the shared lock.
        self._state_writer: Optional[CoalescingStateWriter] = None
        # Items each pipeline stage carried, reported at the end of a batch.
        self._pipeline_stats: dict[str, int] = {}
        self._transfers: Optional[TransferControl] = None
        from .reuse import SessionMemo

        self._queries = SessionMemo(capacity=96, ttl=300)
        if hasattr(type(self.decision_classifier), "recording_batch"):
            self.decision_classifier.reuse_enabled = self.config.CACHE_ENABLED

    # -- shared executors ----------------------------------------------------

    def _alternate_executor(self) -> concurrent.futures.ThreadPoolExecutor:
        pool = self._alternate_pool
        if pool is None:
            pool = concurrent.futures.ThreadPoolExecutor(
                max_workers=max(1, int(self.config.FP_ALTERNATE_FANOUT)),
                thread_name_prefix="ytdl-fp-alternate",
            )
            self._alternate_pool = pool
        return pool

    def _close_executors(self) -> None:
        for attribute in ("_alternate_pool", "_search_executor", "_catalog_pool"):
            pool = getattr(self, attribute, None)
            if pool is not None:
                pool.shutdown(wait=False)
                setattr(self, attribute, None)
        # The decision provider holds a pooled HTTP session for the run; release
        # it with the pools so a batch does not leak connections.
        close = getattr(self.decision_classifier, "close", None)
        if callable(close):
            try:
                close()
            except Exception:
                pass

    def _report_decision_telemetry(self, writer=None) -> None:
        """Report what the run actually cost, per stage and per provider.

        Three numbers decide whether a batch was slow: how long the stages took,
        how many times the decision model was asked, and how long it said each
        answer took. All three were already being computed --
        :meth:`StagePipeline.stage_stats`, :class:`DecisionGate` and the server's
        own ``latency_ms`` -- and none of them were read anywhere outside the
        tests. Without them, "the run was slow" has no way to become "the search
        stage was slow", which is the only form of the observation that suggests
        a fix.
        """
        stats = getattr(self, "_pipeline_stats", None)
        if stats:
            self.events.on_info("Stage throughput: " + ", ".join(f"{k} {v}" for k, v in stats.items()))
        writer = writer or self._state_writer
        # ``write_count`` is a property, not a method: read the value.
        write_count = getattr(writer, "write_count", None)
        if isinstance(write_count, int):
            self.events.on_info(f"State file written {write_count} times (coalesced)")
        gate = getattr(self.decision_classifier, "gate", None)
        if gate is not None and (gate.successes or gate.failures):
            self.events.on_info(
                f"Decision provider: {gate.successes} answered, {gate.failures} failed"
            )
        telemetry = getattr(self.decision_classifier, "telemetry", None)
        if not callable(telemetry):
            return
        try:
            stats = telemetry()
        except Exception:
            return
        if not stats.get("requests"):
            return
        self.events.on_info(
            f"Decision model: {stats['requests']} evaluations, "
            f"{stats['tokens']:,} tokens, "
            f"{stats['mean_latency_ms']:.0f} ms mean / {stats['max_latency_ms']:.0f} ms max, "
            f"up to {stats['max_in_flight']} in flight"
        )

    def _load_channel_trust(self, state):
        """(Re)build the learned channel trust model from the download state."""
        self.channel_trust = ChannelTrust.from_state(state, self.config)
        return self.channel_trust

    def _resolve_reference(self, mb_data, artist, song, allow_itunes=True):
        """
        Build a trustworthy duration reference for this song.

        MusicBrainz is asked first, then the iTunes catalogue. Either can return
        a same-titled recording by a *different* artist, whose duration is that
        recording's and not ours -- and applying a -35 "duration mismatch" to
        every correct candidate on the strength of someone else's recording
        actively demotes the right answer. Both sources are therefore checked
        against the requested title and artist, and a mismatch is surfaced to
        the user because it usually means the song list itself is wrong
        ("Con el alma en las manos" is a Jesús Manuel recording, not Miguel
        Morales; "Coqueta" is Heredero, not Jorge Veloza).

        Returns ``(reference_dict_or_None, warnings)`` where reference_dict has
        ``title``, ``artist``, ``album``, ``duration``, ``source``.
        """
        warnings: list[str] = []
        sources = [("MusicBrainz", mb_data)]
        if allow_itunes:
            sources.append(("iTunes", None))
        for source, payload in sources:
            if source == "iTunes":
                try:
                    payload = fetch_itunes_reference(artist, song)
                except Exception:
                    payload = None
            if not payload:
                continue

            duration = payload.get("duration_seconds" if source == "MusicBrainz" else "duration")
            ref_title = payload.get("title")
            ref_artist = payload.get("artist")
            if not ref_artist and source == "iTunes":
                ref_artist = payload.get("artist")

            if ref_artist:
                query = normalize_title(strip_featuring(artist))
                matched = normalize_title(strip_featuring(ref_artist))
                if (
                    matched
                    and not credit_match(query, matched)
                ):
                    warnings.append(
                        f"{source}: '{ref_title or song}' is credited to {ref_artist}, "
                        f"not {artist} -- ignoring its reference duration. "
                        "Check the artist/song in your list."
                    )
                    continue

            if ref_title and song:
                query_song = normalize_title(strip_featuring(song))
                matched_song = normalize_title(strip_featuring(ref_title))
                if (
                    matched_song
                    and not compatible_title(query_song, matched_song)
                ):
                    continue

            if duration:
                return (
                    {
                        "title": ref_title,
                        "artist": ref_artist,
                        "album": payload.get("album"),
                        "duration": int(duration),
                        "source": source,
                    },
                    warnings,
                )
        return None, warnings

    def download(self, artist, song, output_dir, fmt="mp3", quality="192", skip_existing=False):
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        state = load_state(output_dir, self.config.STATE_FILE)
        self._load_channel_trust(state)
        return self._process_song(
            artist,
            song,
            output_dir,
            fmt,
            quality,
            skip_existing,
            state,
            threading.Lock(),
            threading.Event(),
            set(),
            threading.Lock(),
            {artist: 1},
        )

    def _pipeline_specs(self) -> list[tuple[str, int]]:
        """Stage sizes, each sized against the resource that stage contends for.

        Search and download are network-bound and want more threads than cores.
        Verification is bounded by the AcoustID budget and by how many 90-second
        partials are sensible in flight. The post-download stage decodes audio
        and tags files, so it wants about one worker per core -- oversubscribing
        it does not make it faster, it makes the transcodes running beside it
        slower too.
        """
        cpus = os.cpu_count() or 4
        return [
            ("search", _resolve_stage_workers(self.config.SEARCH_WORKERS, self.workers)),
            (
                "verify",
                _resolve_stage_workers(self.config.VERIFY_WORKERS, self.config.FP_CONCURRENCY),
            ),
            ("download", _resolve_stage_workers(self.config.DOWNLOAD_WORKERS, self.workers)),
            ("finalize", _resolve_stage_workers(self.config.POST_WORKERS, cpus)),
        ]

    def _run_stage(self, job: "_SongJob", stage: str) -> bool:
        """Run one stage. False means the song's fate is settled here."""
        start = time.monotonic()
        if stage == "post":
            stage = "finalize"
        on_stage = getattr(self.events, "on_worker_stage", None)
        if on_stage:
            on_stage(job.artist, job.song, stage)
        job.result.queue_ms[stage] = round((start - job.queued_at) * 1000, 2)
        try:
            if stage == "search":
                return self._stage_select(job)
            if stage == "verify":
                return self._stage_verify(job)
            if stage == "download":
                return self._stage_fetch(job)
            self._stage_finalize(job)
            return False
        finally:
            job.queued_at = time.monotonic()
            job.result.stage_ms[stage] = round(
                job.result.stage_ms.get(stage, 0) + (job.queued_at - start) * 1000, 2
            )

    def _usage(self):
        stats = {"query_" + k: v for k, v in self._queries.stats().items()}
        if hasattr(type(self.decision_classifier), "recording_batch"):
            telemetry = self.decision_classifier.telemetry()
            for key in (
                "requests",
                "tokens",
                "questions_sent",
                "questions_saved",
                "cache_hits",
                "joined",
            ):
                stats["model_" + key] = telemetry.get(key, 0)
        return stats

    def download_batch(
        self,
        songs,
        output_dir,
        fmt="mp3",
        quality="192",
        skip_existing=False,
        report_formats=None,
        update_json_path=None,
    ):
        """Download a batch as a stage-bounded pipeline.

        The stages -- search, verify, download, finalize -- each get their own
        pool sized against their own bottleneck, and hand work on through bounded
        queues. A slow stage therefore pushes back on the stage feeding it rather
        than letting the whole batch queue up behind it, and the batch never has
        every song's search, download and decode in flight at once.

        Results are reported as they complete but returned in the order the songs
        were requested, so a report for a 500-song batch is reproducible.
        """
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        self.config.ARTIST_REPERTOIRE = {normalize_title(a): list(lst or []) for a, lst in songs.items()}
        pairs = [(a, s) for a, lst in songs.items() for s in lst if lst]
        self.events.on_session_start(len(pairs))
        from . import performance

        admission = None
        previous_usage = self._usage()
        artist_counts = dict(Counter(artist for artist, _ in pairs))
        state = load_state(output_dir, self.config.STATE_FILE)
        state_lock = threading.Lock()
        self._load_channel_trust(state)
        stop = threading.Event()
        seen, seen_lock = set(), threading.Lock()

        all_results: list[DownloadResult] = []
        results_lock = threading.Lock()
        slots: dict[str, DownloadResult] = {}
        start = time.monotonic()

        jobs = [
            _SongJob(
                artist=artist,
                song=song,
                output_dir=output_dir,
                fmt=fmt,
                quality=quality,
                skip_existing=skip_existing,
                state=state,
                state_lock=state_lock,
                stop_event=stop,
                seen=seen,
                seen_lock=seen_lock,
                artist_counts=artist_counts,
            )
            for artist, song in pairs
        ]

        # One background writer for the whole run: state writes are coalesced off
        # the lock that every stage shares.
        writer = CoalescingStateWriter(
            state,
            output_dir,
            self.config.STATE_FILE,
            flush_interval=self.config.STATE_FLUSH_INTERVAL,
            flush_batch=self.config.STATE_FLUSH_BATCH,
        ).start()
        self._state_writer = writer
        # The background snapshot and in-session manual choices share the
        # same lock as normal results, including reads by the search stage.
        for job in jobs:
            job.state_lock = writer.lock
        sequential = not self.config.PIPELINE_ENABLED or len(jobs) <= 1
        width = 1 if sequential else dict(self._pipeline_specs())["download"]
        transfers = TransferControl(width, self.config, self.events)
        self._transfers = transfers
        live = getattr(self.events, "live_choices", None)
        if live is not None:
            live.bind(writer, transfers, stop)

        def _publish(job: _SongJob) -> None:
            if job.waiting_retry:
                return
            with results_lock:
                all_results.append(job.result)
                slots[job.key] = job.result
            self.events.on_result(job.result)

        admit = getattr(self.events, "admit_song", None)

        def _on_stage_error(job: "_SongJob", error: BaseException) -> None:
            if isinstance(job, _SongJob):
                job.waiting_retry = False
                job.result.status = "failed"
                job.result.reason = f"{type(error).__name__}: {error}"
                _publish(job)
            else:  # pragma: no cover - defensive
                self.events.on_warn(f"Pipeline stage error: {type(error).__name__}: {error}")

        try:
            if sequential:
                # A one-song batch gains nothing from a pipeline, and running it
                # sequentially keeps interrupt handling and ordering trivial.
                for stages in (("search", "verify", "download", "post"), ("download", "post")):
                    for job in jobs:
                        if stop.is_set():
                            break
                        if stages[0] == "download" and not job.waiting_retry:
                            continue
                        try:
                            if admit and not admit(job.artist, job.song):
                                break
                            for stage in stages:
                                if not self._run_stage(job, stage):
                                    break
                        except Exception as error:
                            _on_stage_error(job, error)
                        else:
                            _publish(job)
            else:
                self._search_executor = concurrent.futures.ThreadPoolExecutor(
                    max_workers=max(1, self.config.SEARCH_WORKERS or self.workers),
                    thread_name_prefix="ytdl-search",
                )
                self._prime_catalogs(jobs)
                specs = self._pipeline_specs()
                if self.config.ADAPT_WORKERS:
                    admission = performance.Admission(
                        specs,
                        gpu=bool(self.use_decider or self.use_kev or self.config.AUDIO_MODELS),
                    )

                observe = getattr(self.events, "on_worker_pools", None)
                on_stage = getattr(self.events, "on_worker_stage", None)
                following = {a: b for (a, _), (b, _) in zip(specs, specs[1:])}
                if observe:
                    observe(dict(specs), len(jobs), admission)

                def _make_stage(name: str):
                    def _run(job: _SongJob):
                        entering = name == "search" or (name == "download" and job.waiting_retry)
                        if entering and admit and not admit(job.artist, job.song):
                            return None
                        if admission is None:
                            proceed = self._run_stage(job, name)
                        else:
                            if on_stage:
                                on_stage(job.artist, job.song, name, "admission")
                            before = time.monotonic()
                            with admission.slot(name, stop):
                                if stop.is_set():
                                    return None
                                delay = time.monotonic() - before
                                if delay >= 0.001:
                                    job.result.queue_ms["throttle"] = round(
                                        job.result.queue_ms.get("throttle", 0) + delay * 1000, 2
                                    )
                                    job.queued_at += delay
                                proceed = self._run_stage(job, name)
                        if proceed:
                            if on_stage and name in following:
                                on_stage(job.artist, job.song, following[name], "queue")
                            return job
                        # Settled here -- downloaded, or failed, or skipped. Every
                        # song produces exactly one result however it ends, so it
                        # is published on the way out rather than by the last
                        # stage, which most songs never reach.
                        _publish(job)
                        return None

                    return _run

                pipeline = StagePipeline[_SongJob](
                    [
                        (name, _make_stage(name), workers) for name, workers in specs
                    ],
                    queue_depth=self.config.PIPELINE_QUEUE_DEPTH,
                    on_error=_on_stage_error,
                    stop_event=stop,
                )
                pipeline.run(jobs)
                self._pipeline_stats = pipeline.stage_stats()
                # Keep the selected URL and the existing job. Do not run search,
                # inference or publication twice, or requeue into a full pipeline.
                pending = [job for job in jobs if job.waiting_retry]
                if pending and not stop.is_set():
                    second = StagePipeline[_SongJob](
                        [
                            (name, _make_stage(name), n)
                            for name, n in specs
                            if name in ("download", "finalize")
                        ],
                        queue_depth=self.config.PIPELINE_QUEUE_DEPTH,
                        on_error=_on_stage_error,
                        stop_event=stop,
                    )
                    second.run(pending)
                    for name, count in second.stage_stats().items():
                        self._pipeline_stats[name] += count
        except KeyboardInterrupt:
            stop.set()
            self.events.on_interrupted(len(all_results), len(pairs), time.monotonic() - start)
        finally:
            if live is not None:
                slots.update(live.close())
            # Flush synchronously before anything else: the caller reads this file
            # as soon as download_batch returns.
            if admission:
                admission.close()
            writer.flush()
            writer.close()
            self._report_decision_telemetry(writer)
            self._state_writer = None
            self._transfers = None
            self._close_executors()

        elapsed = time.monotonic() - start
        # Deterministic order, regardless of which stage happened to finish first.
        ordered = [slots[job.key] for job in jobs if job.key in slots]
        if transfers.stats:
            self.events.on_info(
                f"Red · {transfers.stats['network_attempts']} intentos · "
                f"{transfers.stats['network_recovered_early']} recuperados al reintentar · "
                f"{transfers.stats['network_recovered_late']} recuperados al final"
            )
        if ordered and self.config.PERFORMANCE_HISTORY:
            try:
                usage = {k: v - previous_usage.get(k, 0) for k, v in self._usage().items()}
                usage["cached_pools"] = sum(bool(r.selection_trace.get("cached")) for r in ordered)
                usage.update(transfers.stats)
                summary = performance.summarize(
                    ordered, elapsed, self.decision_provider, admission, usage
                )
                performance.record(output_dir, summary)
            except Exception as exc:
                self.events.on_warn(f"No se pudo registrar el rendimiento del lote · {exc}")
        for name in (
            "search",
            "catalog",
            "retrieval",
            "ranking",
            "inference",
            "verify",
            "fingerprint",
            "audio",
            "download",
            "finalize",
            "throttle",
        ):
            delays = sorted(r.stage_ms[name] for r in ordered if name in r.stage_ms)
            if delays:
                self.events.on_info(f"{name} (ms) p50={delays[(len(delays)-1)//2]:.1f} p95={delays[(95*len(delays)+99)//100-1]:.1f}")
            waits = sorted(r.queue_ms[name] for r in ordered if name in r.queue_ms)
            if waits:
                self.events.on_info(f"queue {name} (ms) p50={waits[(len(waits)-1)//2]:.1f} p95={waits[(95*len(waits)+99)//100-1]:.1f}")
        self.events.on_session_complete(ordered, elapsed)
        if report_formats:
            export_report([r.to_dict() for r in ordered], output_dir, report_formats)
        if update_json_path:
            update_json_file(update_json_path, [r.to_dict() for r in ordered])
        return ordered

    def _prime_catalogs(self, jobs: list["_SongJob"]) -> None:
        """Start loading each artist's album without waiting for any of them.

        One throttled catalogue lookup per artist, overlapping with other artists'
        work, instead of one per song sitting on a single song's critical path.
        Only worth doing when the song list actually names several artists.

        Deliberately not waited on. MusicBrainz allows one request per second
        process-wide, so priming N artists costs about N seconds -- and this used
        to be a barrier: every artist was submitted and then *all* of them joined
        before the pipeline was allowed to start, so a ten-artist batch spent ten
        seconds doing nothing at all before the first song moved. Firing the
        lookups and returning immediately overlaps that wait with real work, and
        costs nothing when it misses: ``_resolve_catalog`` already falls back to
        the per-song lookup, and the catalogue is a pure cache in front of it.
        """
        if not self.musicbrainz:
            return
        by_artist: dict[str, list[str]] = {}
        for job in jobs:
            by_artist.setdefault(job.artist, []).append(job.song)
        if len(by_artist) < 2:
            return

        workers = min(len(by_artist), max(1, self.workers))

        def _prime(artist: str, first_song: str) -> None:
            try:
                self._catalog.prime(artist, first_song, fetch=fetch_musicbrainz)
            except Exception:
                # Warming the cache is best-effort; a failure just means those
                # songs use the per-song lookup they always used.
                pass

        pool = concurrent.futures.ThreadPoolExecutor(
            max_workers=workers, thread_name_prefix="ytdl-catalog"
        )
        self._catalog_pool = pool
        for artist, songs in by_artist.items():
            pool.submit(_prime, artist, songs[0])
        # No join. The daemon threads finish whenever they finish; the batch does
        # not wait for a cache warm-up it can do without.

    def download_url(
        self,
        url,
        output_dir,
        fmt="mp3",
        quality="192",
        max_downloads=None,
        skip_existing=False,
        match_title=None,
        reject_title=None,
    ):
        self.download_url_results(
            url,
            output_dir,
            fmt,
            quality,
            max_downloads,
            skip_existing,
            match_title,
            reject_title,
        )

    def download_url_results(
        self,
        url,
        output_dir,
        fmt="mp3",
        quality="192",
        max_downloads=None,
        skip_existing=False,
        match_title=None,
        reject_title=None,
    ) -> list[DownloadResult]:
        output_dir = Path(output_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        match_re = re.compile(match_title, re.IGNORECASE) if match_title else None
        reject_re = re.compile(reject_title, re.IGNORECASE) if reject_title else None
        scan_opts = build_ytdlp_base_opts(
            output_dir,
            fmt,
            quality,
            quiet=False,
            no_warnings=False,
            progress_hook=None,
            skip_existing=False,
            max_downloads=max_downloads,
            cookies_browser=self.cookies_browser,
            cookies_file=self.cookies_file,
            proxy=self.proxy,
            enable_remote_components=True,
            youtube_player_clients=list(self.config.YOUTUBE_PLAYER_CLIENTS),
            noplaylist=False,
            for_scan=True,
            config=self.config,
        )
        try:
            with yt_dlp.YoutubeDL(scan_opts) as ydl:
                info = ydl.extract_info(url, download=False)
        except Exception as exc:
            self.events.on_download_failed("URL", url, str(exc))
            return []
        if not info:
            return []
        is_single_video = not info.get("entries")
        if is_single_video:
            max_duration = 0 if not self.max_duration_explicit else self.max_duration
            min_duration = 0 if not self.min_duration_explicit else self.min_duration
        else:
            max_duration = self.max_duration
            min_duration = self.min_duration
            if not self.max_duration_explicit or not self.min_duration_explicit:
                hints = []
                if not self.max_duration_explicit:
                    hints.append(
                        f"longer than {self.max_duration}s are skipped "
                        f"(pass --max-duration 0 to include them)"
                    )
                if not self.min_duration_explicit:
                    hints.append(
                        f"shorter than {self.min_duration}s are skipped "
                        f"(pass --min-duration 0 to include them)"
                    )
                self.events.on_warn(f"Playlist/channel: entries {' and '.join(hints)}.")
        entries = list(self._iter_entries(info))
        urls = []
        for e in entries:
            if not e:
                continue
            title = e.get("title", "Unknown")
            uploader = e.get("uploader", "Unknown")
            if match_re and not match_re.search(title):
                self.events.on_warn(f"Skipped (no match): {title}")
                continue
            if reject_re and reject_re.search(title):
                self.events.on_warn(f"Skipped (rejected): {title}")
                continue
            if e.get("is_live"):
                self.events.on_warn(f"Skipped (live): {title}")
                continue
            dur = e.get("duration")
            if dur is not None:
                if min_duration and dur < min_duration:
                    self.events.on_warn(f"Skipped (too short): {title}")
                    continue
                if max_duration and dur > max_duration:
                    self.events.on_warn(f"Skipped (too long): {title}")
                    continue
            iu = e.get("webpage_url") or e.get("url")
            if not iu and e.get("id"):
                iu = f"https://www.youtube.com/watch?v={e['id']}"
            if is_single_video:
                # The requested URL *is* this entry — never drop it.
                if iu:
                    urls.append((uploader, title, iu))
                continue
            if iu and iu != url and "search?" not in iu:
                urls.append((uploader, title, iu))
        if not urls:
            self.events.on_warn("No suitable URLs found.")
            return []
        self.events.on_session_start(len(urls))
        all_results = []
        lock = threading.Lock()
        stop = threading.Event()
        start = time.monotonic()

        def _dl_one(ia, it, iu):
            if stop.is_set():
                return
            result = DownloadResult(artist=ia, song=it)
            target_file = migrate_legacy_audio_path(
                output_dir / sanitize_filename(ia) / f"{sanitize_filename(it)}.{fmt}"
            )
            progress_hook = make_progress_hook(self.events, ia, it)
            options = build_ytdlp_base_opts(
                output_dir=output_dir,
                fmt=fmt,
                quality=quality,
                quiet=True,
                no_warnings=True,
                progress_hook=progress_hook,
                skip_existing=skip_existing,
                cookies_browser=self.cookies_browser,
                cookies_file=self.cookies_file,
                proxy=self.proxy,
                enable_remote_components=True,
                youtube_player_clients=list(self.config.YOUTUBE_PLAYER_CLIENTS),
                noplaylist=True,
                output_template=target_file.with_suffix(".%(ext)s"),
                embed_thumbnail=True,
                config=self.config,
                on_step=lambda message: self.events.on_info(message),
            )
            if skip_existing and target_file.exists():
                self.events.on_skip_existing(ia, it, target_file, True)
                result.status = "skipped"
                result.reason = "File exists"
                result.file_path = target_file
                with lock:
                    all_results.append(result)
                self.events.on_result(result)
                return
            self.events.on_download_start(ia, it, iu)
            try:
                with yt_dlp.YoutubeDL(options) as downloader:
                    info = downloader.extract_info(iu, download=True)
                    if not info:
                        raise RuntimeError("no info_dict")
                    downloaded_file = resolve_downloaded_file(
                        Path(downloader.prepare_filename(info)), fmt
                    )
                    if downloaded_file is None:
                        raise FileNotFoundError("no output file")
                    result.status = "downloaded"
                    result.file_path = downloaded_file
                    result.duration_seconds = info.get("duration")
            except Exception as exc:
                self.events.on_download_failed(ia, it, str(exc))
                result.status = "failed"
                result.reason = str(exc)
            with lock:
                all_results.append(result)
            self.events.on_result(result)

        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=self.workers) as pool:
                fs = [pool.submit(_dl_one, a, t, u) for a, t, u in urls]
                for f in concurrent.futures.as_completed(fs):
                    try:
                        f.result()
                    except Exception:
                        pass
        except KeyboardInterrupt:
            stop.set()
        self.events.on_session_complete(all_results, time.monotonic() - start)
        return all_results

    def verify_library(self, songs, output_dir, fmt="mp3"):
        output_dir = Path(output_dir)
        state = load_state(output_dir, self.config.STATE_FILE)
        state_lock = threading.Lock()
        # A verify pass rewrites the same whole-file document once per song, so
        # it needs the same coalescing the batch path uses; otherwise
        # re-verifying a large library pays O(N^2) writes under a shared lock.
        writer = CoalescingStateWriter(
            state,
            output_dir,
            self.config.STATE_FILE,
            flush_interval=self.config.STATE_FLUSH_INTERVAL,
            flush_batch=self.config.STATE_FLUSH_BATCH,
        ).start()
        self._state_writer = writer
        try:
            return _verify_library(
                songs,
                output_dir,
                fmt,
                self.workers,
                self.acoustid_key,
                self.config,
                self._circuit_breaker,
                self._fp_semaphore,
                self.musicbrainz,
                self.events,
                self._persist,
                state,
                state_lock,
                require_fingerprint=self.require_fingerprint,
                state_filename=self.config.STATE_FILE,
            )
        finally:
            writer.flush()
            writer.close()
            self._state_writer = None

    def download_selected(
        self, artist, song, entry, output_dir, fmt="mp3", quality="192", *, transfers=None
    ):
        """Verify and fetch exactly one explicit choice into a private staging directory."""
        folder = Path(output_dir)
        if any(folder.iterdir()):
            raise ValueError("Expected an empty staging directory")
        job = _SongJob(
            artist=artist,
            song=song,
            output_dir=folder,
            fmt=fmt,
            quality=quality,
            skip_existing=False,
            state={"downloads": {}},
            state_lock=threading.Lock(),
            stop_event=threading.Event(),
            seen=set(),
            seen_lock=threading.Lock(),
            artist_counts={artist: 1},
        )
        job.best = entry
        job.url = entry["webpage_url"]
        job.dur_s = int(entry.get("duration") or 0)
        self._adopt_candidate(job.result, entry)
        job.result.fallback_used = False
        job.result.initial_candidate_id = media_id(entry)
        job.result.selection_method = "manual"
        job.result.candidates_ranked = 1
        self._transfers = transfers
        try:
            for stage in ("verify", "download", "post"):
                if not self._run_stage(job, stage):
                    break
            return job.result
        finally:
            self._transfers = None
            self._close_executors()

    def _process_song(
        self,
        artist,
        song,
        output_dir,
        fmt,
        quality,
        skip_existing,
        state,
        state_lock,
        stop_event,
        seen,
        seen_lock,
        artist_counts,
    ):
        """Run every stage of one song back to back.

        This is the single-song path, and the sequential reference the batch
        pipeline is measured against. The batch drives these same stage methods,
        so a song behaves identically either way.
        """
        job = _SongJob(
            artist=artist,
            song=song,
            output_dir=Path(output_dir),
            fmt=fmt,
            quality=quality,
            skip_existing=skip_existing,
            state=state,
            state_lock=state_lock,
            stop_event=stop_event,
            seen=seen,
            seen_lock=seen_lock,
            artist_counts=artist_counts,
        )
        for stage in ("search","verify","download","post"):
            if not self._run_stage(job,stage):
                break
        return job.result

    # -- stage 1: catalogue reference, search, rank, decide -------------------

    def _stage_select(self, job: _SongJob) -> bool:
        """Everything up to and including choosing a candidate. False = stop."""
        artist, song = job.artist, job.song
        result = job.result

        with job.seen_lock:
            if artist not in job.seen:
                job.seen.add(artist)
                self.events.on_artist_start(artist, job.artist_counts.get(artist, 0))

        if job.stop_event.is_set():
            result.status = "skipped"
            result.reason = "Interrupted"
            return False

        expected = migrate_legacy_audio_path(
            job.output_dir / job.safe_a / f"{job.safe_s}.{job.fmt}"
        )
        with job.state_lock:
            existing = job.state.get("downloads", {}).get(job.key)
        rule = self.config.SELECTION_RULES.get(rule_key(artist, song), {})
        if (
            job.skip_existing
            and has_local_file(existing)
            and (
                not rule.get("_playlist_recording")
                or (
                    not playlist_release_conflict(existing, rule)
                    and f"{platform(existing)}:{media_id(existing)}" not in rule.get("reject", [])
                )
            )
        ):
            md5s = existing.get("md5")
            if expected.exists():
                if md5s:
                    if file_matches_hash(expected, md5s):
                        self.events.on_skip_existing(artist, song, expected, True)
                        result.status = "skipped"
                        result.file_path = expected
                        result.md5 = md5s
                        return False
                    self.events.on_md5_mismatch(artist, song)
                else:
                    self.events.on_skip_existing(artist, song, expected, False)
                    result.status = "skipped"
                    result.file_path = expected
                    return False

        # An explicit --delay is still honoured, but the default is no tax at
        # all. Request pacing is not missing here: every source paces itself at
        # its own call site from per-service token buckets (see ratelimit), which
        # block only when a budget is genuinely exhausted instead of charging
        # every song a fixed toll -- and which also pace the several extractions
        # one song performs, not just the song itself.
        if self.delay[1] > 0:
            apply_delay(self.delay[0], self.delay[1])

        start = time.monotonic()
        job.mb = self._resolve_catalog(artist, song)
        result.stage_ms["catalog"] = round((time.monotonic() - start) * 1000, 2)
        if job.mb and ((job.mb.get("artist") and not credit_match(artist,job.mb["artist"])) or
                       (job.mb.get("title") and not compatible_title(song,job.mb["title"]))):
            job.mb = None
        if self.musicbrainz:
            self.events.on_musicbrainz_result(artist, song, bool(job.mb), job.mb or {})

        best, ranked, src = self._search_and_select(
            artist,
            song,
            job.output_dir,
            job.state,
            job.state_lock,
            job.key,
            result,
            job.stop_event,
            job.mb,
            executor=self._search_executor,
        )
        job.best, job.ranked, job.src = best, ranked, src
        if best is None:
            return False

        job.url = best.get("webpage_url") or best.get("url", "")
        job.dur_s = int(best.get("duration") or 0)
        result.decision_provider = self.decision_provider
        result.source = src
        result.initial_candidate_id = result.final_candidate_id = media_id(best)
        result.url = job.url
        result.matched_title = best.get("title") or ""
        result.album = best.get("album")
        result.fuzzy_score = int(
            fuzz.token_sort_ratio(f"{artist} {song}".lower(), (best.get("title") or "").lower())
        )
        result.duration_seconds = job.dur_s
        result.heuristic_score = int(best.get("_heuristic_score", best.get("_composite_score", 0)))
        result.composite_score = best.get("_composite_score", 0)
        result.score_breakdown = best.get("_score_breakdown", {})
        self._apply_decision(result, best)
        result.candidates_ranked = len(ranked)
        if result.selection_method == "heuristic":
            result.selection_method = self.decision_provider
        return True

    def _resolve_catalog(self, artist: str, song: str) -> Optional[dict]:
        """Catalogue data for a song, from its album's tracklist when available.

        One MusicBrainz search answers one song, and the API is throttled to one
        request per second process-wide -- which used to serialise a whole album
        behind fifteen sequential lookups. An artist's songs are usually an
        album, so once any of them resolves to a release the rest are read off
        that release's tracklist: two throttled calls for the album instead of
        one per song, and an exact tracklist rather than a search-ranked guess.
        """
        if not self.musicbrainz:
            return None

        from_tracklist = self._catalog.from_tracklist(artist, song)
        if from_tracklist is not None:
            return from_tracklist

        data = fetch_musicbrainz(artist, song)
        if data and data.get("release_id"):
            self._catalog.remember_release(artist, data["release_id"])
        return data

    # -- stage 2: fingerprint the leading candidate ---------------------------

    def _stage_verify(self, job: _SongJob) -> bool:
        """Fingerprint check plus the strict-verification gate. False = stop."""
        result, best = job.result, job.best
        artist, song = job.artist, job.song

        start = time.monotonic()
        fp_ok, fp_conf, fp_title, fp_label = self._fingerprint_check(
            artist, song, job.url, job.output_dir, best, job.ranked, result
        )
        result.stage_ms["fingerprint"] = round((time.monotonic() - start) * 1000, 2)
        # Reported on the same scale the gate uses, so the line the user reads
        # ("high confidence") and the reason fingerprinting was skipped agree.
        sc = result.heuristic_score
        self.events.on_verification_status(
            artist,
            song,
            sc,
            "high confidence"
            if sc >= self.config.SCORE_THRESHOLD_SKIP_FINGERPRINT
            else "moderate"
            if sc >= self.config.SCORE_THRESHOLD_REJECT
            else "low",
            fp_label,
        )
        if fp_ok:
            result.decision_needs_review = self._needs_review(result)
        result.fingerprint_verified = fp_ok
        result.fingerprint_confidence = fp_conf
        result.fingerprint_matched_title = fp_title
        result.fingerprint_label = fp_label
        conflict = fp_conf >= self.config.FINGERPRINT_MIN_CONFIDENCE and not fp_ok
        if (self.require_fingerprint or conflict or ((best or {}).get("_edition_risk") or (best or {}).get("_required_recording"))) and not fp_ok:
            self.events.on_warn(
                f"Strict fingerprint: cannot confirm {artist} -- {song} "
                f"({fp_label or 'no match'}). Download blocked."
            )
            result.status = "failed"
            result.reason = "Fingerprint did not confirm the song"
            if conflict or ((best or {}).get("_edition_risk") or (best or {}).get("_required_recording")):
                result.decision_needs_review = True
                result.reason = "Unresolved edition; review required"
            self._save_result(
                job.state,
                job.state_lock,
                job.key,
                "failed",
                job.url,
                None,
                None,
                job.output_dir,
                state_filename=self.config.STATE_FILE,
                writer=self._state_writer,
                result=result,
            )
            return False

        if result.url:
            job.url = result.url
            job.dur_s = result.duration_seconds

        # The fingerprint stage can promote a different candidate, and the
        # download stage can replace it again; both make the originally selected
        # entry the wrong source of the publisher and thumbnail we record.
        best_url = (best or {}).get("webpage_url") or (best or {}).get("url")
        if result.url and result.url != best_url:
            for entry, _, _ in job.ranked:
                if (entry.get("webpage_url") or entry.get("url")) == result.url:
                    job.best = entry
                    break
        return True

    # -- stage 3: download the winner, falling through to alternates ----------

    def _stage_fetch(self, job: _SongJob) -> bool:
        """Download, falling through to the next candidate on failure."""
        result = job.result
        job.waiting_retry = False
        (job.output_dir / job.safe_a).mkdir(parents=True, exist_ok=True)

        dl_file, err, used = self._download_with_fallback(
            job.ranked,
            job.best,
            job.artist,
            job.song,
            job.output_dir,
            job.fmt,
            job.quality,
            job.stop_event,
            job.state,
            job.state_lock,
            job.url,
            job.dur_s,
            result,
            job=job,
        )

        if used is not None:
            # The winning candidate became unplayable; carry the replacement
            # candidate's identity and score into the report.
            job.best = self._adopt_candidate(result, used)
            result.decision_needs_review = self._needs_review(result)
            job.url = result.url or job.url
            job.dur_s = result.duration_seconds

        job.dl_file = dl_file
        if dl_file is None:
            if job.waiting_retry:
                self.events.on_deferred(job.artist, job.song, CAUSES[classify(err)])
                return False
            self.events.on_download_failed(job.artist, job.song, err)
            result.reason = err
            self._save_result(
                job.state,
                job.state_lock,
                job.key,
                "failed",
                job.url,
                None,
                None,
                job.output_dir,
                state_filename=self.config.STATE_FILE,
                writer=self._state_writer,
                result=result,
            )
            return False
        return True

    # -- stage 4: post-download checks, tagging, persistence -----------------

    def _stage_finalize(self, job: _SongJob) -> None:
        best = job.best or {}
        self._post_download_checks(
            job.dl_file,
            job.artist,
            job.song,
            job.url,
            best.get("thumbnail"),
            job.fmt,
            job.dur_s,
            job.state,
            job.state_lock,
            job.key,
            job.result,
            job.output_dir,
            job.mb,
            channel=best.get("channel") or best.get("uploader"),
            channel_url=channel_url_for(best),
        )

    def _uses_audio(self, artist, song):
        return bool(
            self.config.AUDIO_MODELS
            or self.config.SELECTION_RULES.get(rule_key(artist, song), {}).get("reference_audio")
        )

    def _inspect_audio(self, entry, partial, artist, song):
        from .acoustic import inspect_local, conflict
        from .audio_match import compare_files

        started = time.monotonic()
        evidence = {}
        try:
            rule = self.config.SELECTION_RULES.get(rule_key(artist, song), {})
            if rule.get("reference_audio"):
                evidence.update(
                    compare_files(partial, rule["reference_audio"], cache=self.config.CACHE_ENABLED)
                )
            reason = ""
            if evidence and evidence["verdict"] != "match":
                reason = "Local reference fingerprint not confirmed"
            elif self.config.AUDIO_MODELS:
                evidence.update(
                    inspect_local(partial, self.config.AUDIO_MODELS, self.config.AUDIO_PYTHON)
                )
                reason = conflict(evidence, song, rule, self.config.AUDIO_LANGUAGE)
            entry["_audio_evidence"] = dict(evidence, reason=reason)
        except Exception as exc:
            self.events.on_warn(f"Local audio check unavailable: {exc}")
            entry["_audio_evidence"] = dict(evidence, reason="Local audio check unavailable")
        finally:
            entry["_audio_evidence"]["elapsed_ms"] = round((time.monotonic() - started) * 1000, 2)

    def _check_audio(self, entry, url, artist, song, output_dir):
        if "_audio_evidence" not in entry:
            partial = None
            try:
                with self._fp_semaphore:
                    partial = download_partial(url, output_dir, self.events, self.cookies_browser,
                                               self.cookies_file, self.proxy, self.config)
                    if partial is not None:
                        self._inspect_audio(entry, partial, artist, song)
            except Exception as exc:
                self.events.on_warn(f"Audio sample unavailable: {exc}")
            finally:
                if partial:
                    partial.unlink(missing_ok=True)
        return entry.get("_audio_evidence", {"reason": "Audio sample unavailable"})

    def _language_matches(self, entry, url, output_dir):
        language = entry.get("_language_required")
        if not language:
            return True
        if not self.config.LANGUAGE_MODEL:
            return False
        from .language import inspect_language
        partial = None
        try:
            with self._fp_semaphore:
                partial = download_partial(url, output_dir, self.events, self.cookies_browser,
                                           self.cookies_file, self.proxy, self.config)
                if partial is None:
                    return False
                detected, votes = inspect_language(partial,self.config.LANGUAGE_MODEL)
                entry["_language_votes"]=votes
                return detected == language.split("-")[0]
        except Exception as exc:
            self.events.on_warn(f"Language check unavailable: {exc}")
            return False
        finally:
            if partial:
                partial.unlink(missing_ok=True)

    def _download_with_fallback(
        self,
        ranked,
        best,
        artist,
        song,
        output_dir,
        fmt,
        quality,
        stop_event,
        state,
        state_lock,
        url,
        dur_s,
        result,
        job=None,
    ):
        """
        Download the winning candidate, falling through to the next one on failure.

        A dead URL is usually a dead *candidate*, not a transient network fault:
        DRM-protected SoundCloud rips and removed videos fail identically on
        every retry. Re-running the same URL three times with backoff wastes the
        whole budget and then reports failure, even when candidate #2 was
        perfectly playable.

        Returns ``(file, error, used_candidate)``. The third value is set only
        when a replacement candidate was downloaded.
        """
        tried: set[str] = set()
        candidates = [best] + [entry for entry, _, _ in (ranked or [])]
        uses_audio = self._uses_audio(artist, song)
        last_error = ""
        unverified_alternate = False

        for index, entry in enumerate(candidates):
            if stop_event.is_set():
                break
            if entry is None:
                continue
            entry_url = entry.get("webpage_url") or entry.get("url") or (url if index == 0 else "")
            if not entry_url or entry_url in tried:
                continue
            if job and job.retry_url and entry_url != job.retry_url:
                continue
            if index > 0 and not self._accepts_alternate(entry):
                continue
            tried.add(entry_url)
            if not self.config.AUDIO_MODELS and not self._language_matches(entry,entry_url,output_dir):
                last_error = "Requested language not confirmed; review required"
                result.decision_needs_review = True
                continue

            fingerprint = None
            if index > 0:
                attempt = DownloadResult(
                    artist=artist,
                    song=song,
                    heuristic_score=int(
                        entry.get("_heuristic_score", entry.get("_composite_score", 0))
                    ),
                    duration_seconds=int(entry.get("duration") or 0),
                )
                fingerprint = self._fingerprint_check(
                    artist, song, entry_url, output_dir, entry, [], attempt
                )
                if (self.require_fingerprint or entry.get("_edition_risk") or entry.get("_required_recording") or fingerprint[1] >= self.config.FINGERPRINT_MIN_CONFIDENCE) and not fingerprint[0]:
                    unverified_alternate = True
                    continue
                if stop_event.is_set():
                    break
                self.events.on_warn(
                    f"{artist} -- {song}: primary source unusable, trying "
                    f"{entry.get('title') or entry_url} (score {entry.get('_composite_score', 0)})"
                )

            if uses_audio:
                evidence = self._check_audio(entry, entry_url, artist, song, output_dir)
                result.stage_ms["audio"] = result.stage_ms.get("audio", 0) + evidence.get(
                    "elapsed_ms", 0
                )
                if evidence.get("reason"):
                    result.decision_needs_review = True
                    if index == 0:
                        result.audio_evidence = evidence
                    last_error = f"{evidence['reason']}; review required"
                    self.events.on_warn(last_error)
                    continue
                if stop_event.is_set():
                    break
                if index == 0:
                    result.audio_evidence = evidence
            self.events.on_download_start(artist, song, entry_url)
            request = (entry_url, output_dir, fmt, quality, artist, song)
            context = (
                stop_event, state, state_lock, self.cookies_browser, self.cookies_file,
                self.proxy, getattr(result, "stage_ms", None),
            )
            if self._transfers and job:
                dl_file, err = self._transfers.run(
                    execute_download, *request, *context, deferred=bool(job.retry_url),
                    manual=result.selection_method == "manual",
                )
                if not dl_file and self._transfers.can_defer(err):
                    if (
                        result.selection_method != "manual"
                        and not job.retry_url
                        and not stop_event.is_set()
                    ):
                        job.retry_url = entry_url
                        job.waiting_retry = True
                    return None, err, None
            else:
                dl_file, err = execute_download(*request, self.events, self.config, *context)
            if dl_file is not None:
                if fingerprint is not None:
                    (
                        result.fingerprint_verified,
                        result.fingerprint_confidence,
                        result.fingerprint_matched_title,
                        label,
                    ) = fingerprint
                    result.recording_id = attempt.recording_id
                    result.fingerprint_label = f"{label or 'no match'} (alternate candidate)"
                return dl_file, "", (entry if index > 0 else None)
            last_error = err

        if unverified_alternate:
            last_error = f"{last_error}. Alternate candidates could not be confirmed by fingerprint"
        return None, last_error, None

    def _accepts_alternate(self, entry: dict) -> bool:
        """Apply the active selection policy to the replacement's own verdict."""
        if entry.get("_release_conflict") or entry.get("_role_risk"):
            return False
        if entry.get("_review_reason") or entry.get("_decision_failed_gates"):
            return False
        if self.decision_classifier is not None:
            return (
                entry.get("_decision_evaluated") is True
                and entry.get("_decision_eligible") is True
                and float(entry.get("_decision_probability") or 0) >= self.decision_threshold
            )
        return entry.get("_composite_score", 0) >= self.score_threshold

    def _resolve_by_audio(self, ranked, artist, song, folder, result, stop):
        """Compare close releases with an explicit reference before the model decides."""
        started = time.monotonic()
        matched = []
        checks = []
        for entry, score, _ in ranked:
            if stop.is_set() or len(checks) >= 3 or score < self.score_threshold:
                break
            if (
                not entry.get("_release_conflict")
                or entry.get("_review_reason")
                or entry.get("_role_risk")
            ):
                continue
            url = entry.get("webpage_url") or entry.get("url")
            if not url:
                continue
            evidence = self._check_audio(entry, url, artist, song, folder)
            checks.append(
                dict(
                    id=media_id(entry),
                    verdict=evidence.get("verdict", "unavailable"),
                    distance=evidence.get("fingerprint_distance"),
                )
            )
            if evidence.get("verdict") == "match" and not evidence.get("reason"):
                entry["_release_conflict"] = False
                entry["_edition_risk"] = entry.get("_risk_before_release", True)
                matched.append(entry)
            else:
                entry["_review_reason"] = "reference_not_confirmed"
        result.stage_ms["reference"] = round((time.monotonic() - started) * 1000, 2)
        result.selection_trace["audio_checks"] = checks
        # Preserve independent vetoes and require the model to evaluate only matches.
        for entry, _, _ in ranked:
            if not any(entry is candidate for candidate in matched) and not entry.get(
                "_review_reason"
            ):
                entry["_review_reason"] = "reference_not_confirmed"
        return matched[0] if matched else None

    def _search_and_select(
        self,
        artist,
        song,
        output_dir,
        state,
        state_lock,
        key,
        result,
        stop_event,
        mb_data,
        executor=None,
    ):
        opts = {
            "max_results": self.max_results,
            # Fetch budget is deliberately decoupled from the presentation
            # budget above; see search.search_with_variants.
            "fetch_multiplier": self.config.FETCH_MULTIPLIER,
            "min_fetch_per_query": self.config.MIN_FETCH_PER_QUERY,
            "cookies_browser": self.cookies_browser,
            "cookies_file": self.cookies_file,
            "proxy": self.proxy,
            "config": self.config,
        }
        reference, reference_warnings = self._resolve_reference(
            mb_data, artist, song, allow_itunes=self.musicbrainz
        )
        for message in reference_warnings:
            self.events.on_warn(message)
        mb_duration = reference["duration"] if reference else None
        rule = self.config.SELECTION_RULES.get(rule_key(artist, song), {})
        if reference and reference["source"] == "iTunes":
            mb_data = {
                "title": reference["title"],
                "artist": reference["artist"],
                "album": reference["album"],
            }
        elif mb_data and (
            (mb_data.get("artist") and not credit_match(artist, mb_data["artist"]))
            or (mb_data.get("title") and not compatible_title(song, mb_data["title"]))
        ):
            mb_data = None
        if rule:
            mb_data = {
                **(mb_data or {}),
                **{k: rule[k] for k in ("album", "language") if rule.get(k)},
            }
        best, ranked, src = None, [], None
        if stop_event.is_set():
            result.status = "skipped"
            return best, ranked, src
        self.events.on_search_start(artist, song, "parallel sources")
        sources_event = getattr(self.events, "on_search_sources", None)
        if sources_event:
            opts = {**opts, "_sources_event": lambda names: sources_event(artist, song, names)}
        notes: list[str] = []
        opts["catalog_notes"] = notes
        opts.update(
            query_memo=self._queries if self.config.CACHE_ENABLED else None,
            search_trace=result.selection_trace,
            min_duration=self.min_duration,
            max_duration=self.max_duration,
            score_threshold=self.score_threshold,
        )
        search_kwargs = {"executor": executor} if executor is not None else {}
        started = time.monotonic()
        result.decision_id = uuid4().hex
        raw = search_all_sources(
            artist,
            song,
            self.sources,
            opts,
            mb_data=mb_data,
            channel_trust=self.channel_trust if self.channel_search else None,
            config=self.config,
            **search_kwargs,
        )
        result.stage_ms["retrieval"] = round((time.monotonic() - started) * 1000, 2)
        if raw:
            started = time.monotonic()
            if mb_data:
                raw = [dict(row, _reference_album=mb_data.get("album"), _reference_recording=mb_data.get("mb_id")) for row in raw]
            found, ranked = select_best_result(
                raw,
                artist,
                song,
                mb_duration,
                self.config,
                None,
                None,
                self.min_duration if self.min_duration_explicit else None,
                self.max_duration if self.max_duration_explicit else None,
                self.score_threshold,
                self.channel_trust if self.channel_search else None,
            )
            result.stage_ms["ranking"] = round((time.monotonic() - started) * 1000, 2)
            if (
                not found
                and ranked
                and ranked[0][0].get("_release_conflict")
                and rule.get("reference_audio")
            ):
                found = self._resolve_by_audio(ranked, artist, song, output_dir, result, stop_event)
            has_sel = hasattr(self.events, "selector_fn") and callable(self.events.selector_fn)
            has_con = hasattr(self.events, "confirm_fn") and callable(self.events.confirm_fn)
            if not ranked:
                self.events.on_search_failed(artist, song, self.sources)
            elif found and found.get("_confirmed"):
                result.selection_method = (
                    "playlist-id" if rule.get("_playlist_recording") else "user-confirmed"
                )
                self.events.on_candidates_scored(artist, song, ranked)
            elif self.decision_classifier is not None:
                inference_start = getattr(self.events, "on_inference_start", None)
                if inference_start:
                    inference_start(artist, song, self.decision_provider)
                decision_best = None
                decision_ranked = None
                decision_error = None
                decision_reference = mb_data
                if self.config.COMPARE_FINALISTS and not rule.get("reference_audio"):
                    from .finalist_audio import comparator

                    decision_reference = dict(
                        mb_data or {}, _compare_audio=comparator(self, result, stop_event)
                    )
                started = time.monotonic()
                try:
                    decision_best, decision_ranked = self.decision_classifier.select(
                        artist,
                        song,
                        [entry for entry, _, _ in ranked],
                        reference_metadata=decision_reference,
                        runs=self.decision_runs,
                    )
                    if self.config.ACCEPTANCE_CALIBRATION:
                        from .learned import acceptance
                        for candidate, _, _ in decision_ranked:
                            candidate["_acceptance_probability"] = acceptance(
                                candidate, self.config.ACCEPTANCE_CALIBRATION
                            )
                except JevEvaluationError as exc:
                    decision_error = exc
                    # Reported once per run, not once per song: a provider that
                    # has been given up on has nothing new to say 999 more times.
                    notice = (
                        self.decision_classifier.gate.give_up_notice()
                        if hasattr(self.decision_classifier, "gate")
                        else None
                    )
                    if notice:
                        self.events.on_warn(notice)
                except Exception:
                    # A provider crash must not hide the candidates that
                    # retrieval already found from the person using the panel.
                    self.events.on_candidates_scored(artist, song, ranked)
                    raise

                result.stage_ms["inference"] = round((time.monotonic() - started) * 1000, 2)
                if decision_ranked:
                    ranked = decision_ranked
                result.selection_method = self.decision_provider
                self.events.on_candidates_scored(artist, song, ranked)

                backup = next(
                    (
                        entry
                        for entry, _, _ in ranked
                        if entry.get("_decision_eligible", True)
                        and not entry.get("_decision_failed_gates")
                        and not entry.get("_review_reason")
                        and not entry.get("_edition_risk")
                        and not entry.get("_role_risk")
                        and not (decision_error and needs_model_review(entry, artist, song, mb_data))
                        and entry.get("_decision_stable", True)
                        and entry.get("_decision_evaluated") is not False
                        and entry.get("_heuristic_score", entry.get("_composite_score", 0))
                        >= max(self.score_threshold, self.config.SCORE_THRESHOLD_SKIP_FINGERPRINT)
                        and (entry.get("_decision_contract") or 0) < 4
                    ),
                    None,
                )
                if decision_best is None and (
                    self.decision_provider == "decider" or backup is None
                ):
                    found = None
                    result.candidates_ranked = len(ranked)
                    result.decision_needs_review = decision_error is None
                    evaluated = sum(bool(r.get("_decision_evaluated")) for r, _, _ in ranked)
                    if all(r.get("_decision_evaluated") is not None for r, _, _ in ranked):
                        result.selection_trace["evaluated"] = evaluated
                    provider = self.decision_provider.capitalize()
                    if decision_error is not None:
                        result.reason = f"{provider} evaluation failed: {decision_error}"
                    else:
                        stage = "Search" if result.selection_trace.get("evaluated") == 0 else provider
                        rejection = self._decision_rejection_reason(ranked[0][0])
                        result.reason = f"{stage}: {rejection}; no valid heuristic candidate; review required"
                    self.events.on_warn(result.reason)
                elif decision_best is None:
                    # Legacy classifiers can return unscored rows. Never override a v4 abstention.
                    found = backup
                    result.selection_method = f"{self.decision_provider}-fallback"
                    found["_fp_risk"] = True
                    self.events.on_warn(
                        f"{self.decision_provider}: {decision_error or 'no decision'}; using heuristic fallback"
                    )
                else:
                    found = decision_best
            else:
                self.events.on_candidates_scored(artist, song, ranked)
            if ranked:
                if not found and not result.reason:
                    result.decision_needs_review = True
                    result.reason = "No compatible recording; review required"
                if has_sel:
                    with self._selection_lock:
                        if stop_event.is_set():
                            result.status = "skipped"
                            result.reason = "Interrupted"
                            return best, ranked, src
                        chosen = self.events.selector_fn(artist, song, ranked)
                    if chosen is None:
                        result.status = "skipped"
                        result.reason = "User skipped"
                        return best, ranked, src
                    best, src = chosen, chosen.get("_source", "unknown")
                    result.reason = None
                    result.decision_needs_review = False
                elif found is not None:
                    if has_con and not self.events.confirm_fn(artist, song, found):
                        result.status = "skipped"
                        result.reason = "User skipped"
                        return best, ranked, src
                    best, src = found, found.get("_source", "unknown")
        else:
            for s in self.sources:
                self.events.on_no_results(artist, song, s)
        if ranked:
            from .active_review import capture_competition
            from .adaptive import trace_selection

            capture_competition(ranked)
            result.selection_trace.update(trace_selection(ranked, best, self.score_threshold))
            self._log_decision_calibration(
                artist, song, ranked, best, result.reason or result.selection_method, result.decision_id
            )
        if best is None:
            if result.reason is None:
                result.decision_needs_review = True
                self.events.on_search_failed(artist, song, self.sources)
                result.reason = "No valid result"
            if rule.get("_playlist_recording") and not rule.get("youtube_id"):
                notes.insert(0, "No se confirmó el álbum o la edición solicitados.")
            if notes:
                result.reason += f" ({notes[0]})"
            self._save_result(
                state,
                state_lock,
                key,
                "failed",
                None,
                None,
                None,
                output_dir,
                state_filename=self.config.STATE_FILE,
                writer=self._state_writer,
                result=result,
            )
        return best, ranked, src

    def _fingerprint_check(self, artist, song, url, output_dir, best, ranked, result):
        fp_ok, fp_conf, fp_title, fp_label = False, 0.0, None, "disabled"
        # The threshold is calibrated against the heuristic's 0-165 scale, so it
        # must be compared with the heuristic score. `_composite_score` means
        # different things depending on the provider: with a decision model
        # running it holds a probability x100, so the same 70 would read as a
        # different decision in the two modes.
        sc = result.heuristic_score
        threshold = self.config.SCORE_THRESHOLD_SKIP_FINGERPRINT
        risk = bool((best or {}).get("_fp_risk"))
        needs = (
            self.force_fingerprint
            or self.require_fingerprint
            or (
                bool(self.acoustid_key)
                and not self.skip_fingerprint
                and self.fpcalc_available
                and (sc < threshold or risk)
            )
        )
        if (
            self.acoustid_key
            and sc >= threshold
            and not risk
            and not self.require_fingerprint
            and not self.force_fingerprint
        ):
            fp_label = f"skipped -- heuristic {sc} >= {threshold}"
        elif self.acoustid_key and not self.fpcalc_available:
            fp_label = "disabled -- fpcalc not found"
        elif self.skip_fingerprint:
            fp_label = "disabled -- --skip-fingerprint"
        if needs:
            result.recording_id = None
            self.events.on_fingerprint_start(artist, song, self.config.PARTIAL_DOWNLOAD_SECONDS)
            # A remembered verdict costs nothing, and the same upload is a
            # candidate for several songs of an artist and for every --retry.
            cached = self._fingerprint_cache.get(url, artist, song)
            if cached is not None:
                fp_ok, fp_conf, fp_title = cached.as_tuple()
                fp_label = (
                    f"verified {fp_conf:.0%} conf. (cached)" if fp_ok else cached.matched_title
                )
                self.events.on_fingerprint_result(artist, song, fp_ok, fp_conf, fp_title)
            elif self._fingerprint_cache.coalesce(url, artist, song):
                # Another worker is already spending one of three requests per
                # second on this exact check; wait for its answer rather than
                # duplicating the request.
                cached = self._fingerprint_cache.get(url, artist, song)
                if cached is not None:
                    fp_ok, fp_conf, fp_title = cached.as_tuple()
                    fp_label = (
                        f"verified {fp_conf:.0%} conf. (shared)" if fp_ok else cached.matched_title
                    )
                else:
                    fp_ok, fp_conf, fp_title = False, 0.0, None
                    fp_label = "fingerprint check did not complete"
            else:
                try:
                    fp_ok, fp_conf, fp_title, fp_label, *ids = self._fingerprint_one(
                        url,
                        artist,
                        song,
                        output_dir,
                        expected_duration=int(result.duration_seconds or 0) or None,
                        **({"audio_entry": best} if self._uses_audio(artist, song) else {}),
                    )
                    result.recording_id = ids[0] if ids else None
                finally:
                    release_fingerprint_slot(self._fingerprint_cache, url, artist, song)
            if cached is not None:
                result.recording_id = cached.recording_id
            if fp_ok and not self._matches_recording(best or {}, result.recording_id):
                fp_ok = False
                fp_label = "Different MusicBrainz recording"
                result.recording_id = None
            if not fp_ok:
                if fp_conf > 0.4:
                    self.events.on_fingerprint_low_confidence(artist, song, fp_title)
                else:
                    self.events.on_fingerprint_no_match(artist, song)
                if ranked and (risk or fp_conf > 0.4 or self.require_fingerprint):
                    alternate = self._try_next_fp(ranked, artist, song, output_dir, result, url)
                    if alternate[0]:
                        return alternate
                if fp_label is None:
                    fp_label = "no AcoustID match"
        return fp_ok, fp_conf, fp_title, fp_label

    @staticmethod
    def _matches_recording(entry, recording_id):
        required = entry.get("_required_recording") or entry.get("recording_id")
        reference = entry.get("_reference_recording")
        if required:
            return required == recording_id
        return not reference or reference == recording_id

    def _fingerprint_one(
        self,
        url: str,
        artist: str,
        song: str,
        output_dir: Path,
        expected_duration: Optional[int] = None,
        audio_entry: Optional[dict] = None,
    ) -> tuple[bool, float, Optional[str], Optional[str], Optional[str]]:
        """Partial-download one candidate, fingerprint it, and cache the verdict.

        The semaphore wraps the partial download as well as the lookup. That is
        deliberate: the AcoustID rate limit only paces the API call, and pacing
        the download around it too would have wasted the budget -- but bounding
        concurrent partials is still what keeps a batch from putting dozens of
        90-second clips in flight at once.

        ``expected_duration`` is the candidate's **own** length, passed on so
        AcoustID is told how long the track really is rather than how long the
        excerpt is. See :func:`~ytdl_core.fingerprint.verify_fingerprint` for why
        that difference decides whether anything matches at all.
        """
        partial = None
        try:
            with self._fp_semaphore:
                partial = download_partial(
                    url,
                    output_dir,
                    self.events,
                    self.cookies_browser,
                    self.cookies_file,
                    self.proxy,
                    self.config,
                )
                if partial is None:
                    self.events.on_fingerprint_partial_failed(artist, song)
                    return False, 0.0, None, "partial download failed", None

                recording_ids: list[str] = []
                verified, confidence, title = verify_fingerprint(
                    partial,
                    artist,
                    song,
                    self.acoustid_key,
                    self.config,
                    self._circuit_breaker,
                    expected_duration=expected_duration,
                    on_warn=self.events.on_warn,
                    on_info=self.events.on_info,
                    on_recording=recording_ids.append,
                    on_fingerprint_error=self.events.on_fingerprint_error,
                )
                label = (
                    f"verified {confidence:.0%} conf."
                    if verified
                    else title
                    if title and confidence > 0
                    else "no AcoustID match"
                )
                self.events.on_fingerprint_result(artist, song, verified, confidence, title)
                self._fingerprint_cache.put(
                    url,
                    artist,
                    song,
                    FingerprintVerdict(
                        verified, confidence, title, recording_ids[0] if recording_ids else None
                    ),
                )
                if (
                    audio_entry is not None
                    and "_audio_evidence" not in audio_entry
                    and (verified or confidence < self.config.FINGERPRINT_MIN_CONFIDENCE)
                ):
                    self._inspect_audio(audio_entry, partial, artist, song)
                return verified, confidence, title, label, recording_ids[0] if recording_ids else None
        finally:
            if partial and partial.exists():
                partial.unlink(missing_ok=True)

    @staticmethod
    def _adopt_candidate(result, entry):
        """Re-point ``result`` at a replacement candidate and copy its verdict.

        A candidate can be replaced twice: once when the fingerprint stage
        promotes a better match, and again when the download stage finds the
        winner unplayable. Both times every number we recorded has to travel
        with the candidate, otherwise the state ends up describing a song we
        did not actually download.
        """
        result.final_candidate_id = media_id(entry)
        result.url = entry.get("webpage_url") or entry.get("url") or result.url
        result.source = entry.get("_source", result.source)
        result.matched_title = entry.get("title") or result.matched_title
        result.album = entry.get("album")
        result.duration_seconds = int(entry.get("duration") or 0)
        result.heuristic_score = int(
            entry.get("_heuristic_score", entry.get("_composite_score", 0))
        )
        result.composite_score = entry.get("_composite_score", result.composite_score)
        result.score_breakdown = entry.get("_score_breakdown", result.score_breakdown)
        MusicDownloader._copy_decision(result, entry)
        if result.selection_trace:
            from .adaptive import trace_selection

            replacement = trace_selection([], entry, 0)
            for field in ("selected", "source", "editions", "competition", "signals", "basis"):
                result.selection_trace.pop(field, None)
                if field in replacement:
                    result.selection_trace[field] = replacement[field]
            result.selection_trace["basis"] = "sustitución tras verificación o descarga"
        result.fallback_used = True
        return entry

    @staticmethod
    def _copy_decision(result: "DownloadResult", entry: dict) -> None:
        """Move a decision model's verdict from a candidate entry onto the result."""
        from .learned import selection_snapshot

        result.selection_snapshot = selection_snapshot(entry)
        result.audio_evidence = entry.get("_audio_evidence")
        result.decision_provider = str(
            entry.get("_decision_provider") or result.decision_provider
        ).lower()
        result.decision_contract = entry.get("_decision_contract")
        result.calibrated_probability = entry.get("_calibrated_probability")
        result.acceptance_probability = entry.get("_acceptance_probability")
        result.decision_stability_measured = bool(entry.get("_decision_stability_measured"))
        result.decision_probability = entry.get("_decision_probability")
        result.decision_samples = list(entry.get("_decision_samples") or [])
        result.decision_runs = int(entry.get("_decision_runs") or 0)
        result.decision_threshold = entry.get("_decision_threshold")
        result.decision_dimensions = {
            key: float(value) for key, value in (entry.get("_decision_dimensions") or {}).items()
        }
        result.decision_failed_gates = list(entry.get("_decision_failed_gates") or [])
        result.decision_spread = float(entry.get("_decision_spread") or 0.0)
        result.decision_stable = bool(entry.get("_decision_stable", True))
        result.decision_choice_probability = entry.get("_decision_choice_probability")
        result.decision_confidence = entry.get("_decision_confidence")

    def _log_decision_calibration(
        self, artist: str, song: str, ranked: list, decision_best: Optional[dict], reason=None, decision_id=None
    ) -> None:
        """Append one JSONL record per song with every gate score.

        The gate floors are the load-bearing numbers in the whole decision path and
        they were set by reading a five-song run by hand. This writes the data that
        replaces that reading: for every candidate, its six dimension scores, whether
        it cleared each floor, its heuristic score and whether it was selected. Once
        there are a few hundred lines the floors can be placed where the correct and
        incorrect distributions actually separate, instead of where one screenful
        suggested.

        No label is written because the run does not have one -- which candidate was
        *correct* is only knowable by listening. So the file is the model's opinion
        plus the deterministic signals, and labelling it is a manual pass over the
        same rows. That is still strictly more than the run log showed, which printed
        `veto identity/origin/form` and hid every number behind it.

        Best-effort throughout: a calibration aid that can fail a download would be
        the wrong trade in both directions.
        """
        path = (self.config.DECISION_CALIBRATION_LOG or "").strip()
        if not path or not ranked:
            return

        def heuristic(entry: dict) -> int:
            value = entry.get("_heuristic_score")
            if value is None:
                value = entry.get("_composite_score")
            return int(value or 0)

        selected_id = media_id(decision_best or {})
        candidates = []
        for entry, _score, _breakdown in ranked:
            dimensions = entry.get("_decision_dimensions") or {}
            candidates.append(
                {
                    "id": media_id(entry),
                    "platform": platform(entry),
                    "source": entry.get("_source"),
                    "hits": entry.get("_hits", []),
                    "calibrated_probability": entry.get("_calibrated_probability"),
                    "acceptance_probability": entry.get("_acceptance_probability"),
                    "album": entry.get("album"),
                    "artists": entry.get("artists"),
                    "version": entry.get("_decision_contract"),
                    "questions": entry.get("_decision_questions", []),
                    "comparison": entry.get("_decision_comparison"),
                    "reference_duration": entry.get("_reference_duration"),
                    "reason": entry.get("_review_reason"),
                    "evidence": entry.get("_heuristic_breakdown", entry.get("_score_breakdown")),
                    "title": entry.get("title"),
                    "channel": entry.get("channel") or entry.get("uploader"),
                    "duration": entry.get("duration"),
                    "heuristic": heuristic(entry),
                    "provenance": provenance_signal(entry, artist),
                    "evaluated": bool(entry.get("_decision_evaluated")),
                    "score": entry.get("_decision_score"),
                    "eligible": entry.get("_decision_eligible"),
                    "shielded": bool(entry.get("_decision_shielded")),
                    "failed_gates": list(entry.get("_decision_failed_gates") or []),
                    "dimensions": {
                        key: round(float(value), 4) for key, value in dimensions.items()
                    },
                    "ranking_score": (
                        round(float(entry["_decision_ranking_score"]), 4)
                        if entry.get("_decision_ranking_score") is not None
                        else None
                    ),
                    "selected": (
                        media_id(entry) == selected_id
                        and platform(entry) == platform(decision_best or {})
                    )
                    if selected_id
                    else entry is decision_best,
                }
            )

        record = {
            "event": "selection",
            "decision_id": decision_id,
            "artist": artist,
            "song": song,
            "contract": next(
                (r["_decision_contract"] for r, _, _ in ranked if r.get("_decision_contract")),
                RECORDING_CONTRACT if any("_main_title" in r for r, _, _ in ranked) else QUESTION_CONTRACT_VERSION,
            ),
            "provider": self.decision_provider,
            "model": str(
                getattr(self.decision_classifier, "_discovered_model", None)
                or getattr(self.decision_classifier, "model", None)
                or ""
            ),
            "outcome": str(reason or ""),
            "feedback": self.config.SELECTION_RULES.get(rule_key(artist, song), {}),
            "gate_floors": dict(self.config.DECISION_GATE_FLOORS or {}),
            "threshold": self.decision_threshold,
            "candidates": candidates,
        }
        self._append_decision_event(record)

    def _append_decision_event(self, record):
        path = (self.config.DECISION_CALIBRATION_LOG or "").strip()
        if not path:
            return
        line = json.dumps(record, ensure_ascii=False)
        with self._calibration_lock:
            try:
                with open(path, "a", encoding="utf-8") as handle:
                    handle.write(line + "\n")
            except OSError:
                # A full disk or a read-only path must not fail the song.
                self._calibration_warned = True

    @staticmethod
    def _decision_rejection_reason(entry: dict) -> str:
        """Explain a rejection with the dimension that caused it.

        The gate scores travel with the reason. "Rejected on origin" names the
        dimension but not the number, and the number is the thing that says whether
        the floor is wrong or the candidate is -- which is the difference between
        retuning a constant and investigating a search.
        """
        if entry.get("_review_reason"):
            return f"rejected on {entry['_review_reason']}"
        if entry.get("_heuristic_score", entry.get("_composite_score", 0)) <= HARD_REJECT_SCORE:
            return "rejected by title or version"
        failed = list(entry.get("_decision_failed_gates") or [])
        if failed:
            dimensions = entry.get("_decision_dimensions") or {}
            detail = ", ".join(
                f"{key} {float(dimensions[key]):.0%}" for key in failed if key in dimensions
            )
            return f"rejected on {'/'.join(failed)}" + (f" ({detail})" if detail else "")
        if not entry.get("_decision_stable", True):
            return f"unstable across runs (spread {float(entry.get('_decision_spread') or 0):.0%})"
        # Prefer the real ranking score: `_decision_probability` is forced to 0 for a
        # vetoed candidate, so quoting it here printed "best score 0%" and explained
        # nothing. This is the number that was actually computed.
        score = entry.get("_decision_ranking_score")
        if score is None:
            score = entry.get("_decision_probability") or 0
        return f"best score {float(score):.0%} is below threshold"

    def _apply_decision(self, result: "DownloadResult", entry: dict) -> None:
        """Copy a decision model's verdict, then judge whether it needs a human.

        The model is not just "yes/no" here: it reports per-dimension
        probabilities and run-to-run spread. A candidate that only just cleared
        the threshold, or whose answers moved between runs, is a case for review
        rather than an automatic download.
        """
        self._copy_decision(result, entry)
        result.decision_needs_review = self._needs_review(result) or bool(entry.get("_fp_risk"))

    def _needs_review(self, result: "DownloadResult") -> bool:
        """Whether a human should look at this pick before trusting it."""
        competition = result.selection_trace.get("competition", {})
        if competition.get("disagreement") or (result.audio_evidence or {}).get("reason"):
            return True
        if result.decision_threshold is None or result.decision_probability is None:
            return False
        if result.decision_failed_gates or not result.decision_stable:
            return True
        margin = self.config.DECISION_REVIEW_MARGIN
        probability = float(result.decision_probability)
        # Only just above threshold, or only just below it: either way the model
        # did not really settle the question.
        return (
            result.decision_threshold <= probability < result.decision_threshold + margin
            or result.decision_threshold - margin <= probability < result.decision_threshold
        )

    def _diversified_alternates(self, ranked, current_url: str) -> list:
        """Pick alternate candidates worth a second fingerprint.

        Taking the next *N* by score spends the partial-download and AcoustID
        budget on near-duplicates of the candidate that just failed -- a live
        rip and its "radio edit" score almost identically and answer identically.
        Choosing by marginal relevance instead means each speculative check is
        a genuinely different recording, which is the only way the fan-out can
        change the outcome.

        Ties fall back to score order, so the choice stays deterministic.
        """
        pool = []
        seen_urls = {current_url}
        for entry, score, _ in ranked:
            url = entry.get("webpage_url") or entry.get("url")
            if not url or url in seen_urls or not self._accepts_alternate(entry):
                continue
            title = normalize_title(strip_featuring((entry.get("title") or "").lower()))
            if title:
                seen_urls.add(url)
                pool.append((title, int(score or 0), entry))
        if not pool:
            return []

        chosen: list[dict] = []
        chosen_titles: list[str] = []
        remaining = list(pool)
        while remaining and len(chosen) < max(1, int(self.config.FP_ALTERNATE_FANOUT)):
            best_entry = None
            best_rank = None
            for index, (title, score, entry) in enumerate(remaining):
                similarity = max(
                    (fuzz.token_set_ratio(title, already) for already in chosen_titles), default=0
                )
                # Higher is better: reward low similarity to what is already
                # chosen, and use score only to break ties.
                rank = (1000 - similarity) * 1000 + score
                if best_rank is None or rank > best_rank:
                    best_rank = rank
                    best_entry = index
            title, _score, entry = remaining.pop(best_entry or 0)
            chosen.append(entry)
            chosen_titles.append(title)
        return chosen

    def _try_next_fp(self, ranked, artist, song, output_dir, result, current_url):
        """Fingerprint alternates in parallel and adopt the first real match.

        Done one at a time this cost, per alternate, a full partial download plus
        a rate-limited lookup plus a fixed 0.35s sleep -- all serialised. Running
        the top alternates concurrently turns the worst case from the sum of
        those latencies into roughly the slowest one. The AcoustID budget still
        serialises the API calls themselves, which is correct: that limit is
        real.
        """
        alternates = self._diversified_alternates(ranked, current_url)
        if not alternates:
            return False, 0.0, None, "low confidence (no alternate match)"

        pool = self._alternate_executor()

        def _check(entry: dict):
            url = entry.get("webpage_url") or entry.get("url", "")
            if not url:
                return entry, False, 0.0, None
            cached = self._fingerprint_cache.get(url, artist, song)
            if cached is not None:
                entry["_fp_id"] = cached.recording_id
                return entry, cached.verified, cached.confidence, cached.matched_title
            try:
                verified, confidence, title, _label, *ids = self._fingerprint_one(
                    url,
                    artist,
                    song,
                    output_dir,
                    # Each alternate is a different recording, so each needs its
                    # own length declared. Reusing the winner's would search for
                    # the wrong track.
                    expected_duration=int(entry.get("duration") or 0) or None,
                )
                entry["_fp_id"] = ids[0] if ids else None
            except Exception:
                return entry, False, 0.0, None
            return entry, verified, confidence, title

        # Submit in rank order so the best alternate is checked first; results
        # are collected in that same order, which keeps selection deterministic.
        futures = [pool.submit(_check, entry) for entry in alternates]
        for future in futures:
            try:
                entry, verified, confidence, title = future.result()
            except Exception:
                continue
            if verified and self._matches_recording(entry, entry.get("_fp_id")):
                self._adopt_candidate(result, entry)
                result.recording_id = entry.get("_fp_id")
                result.decision_needs_review = self._needs_review(result)
                return True, confidence, title, f"verified next candidate {confidence:.0%}"
        return False, 0.0, None, "low confidence (no alternate match)"

    def _post_download_checks(
        self,
        downloaded_file,
        artist,
        song,
        url,
        thumbnail,
        fmt,
        expected_duration,
        state,
        state_lock,
        key,
        result,
        output_dir,
        musicbrainz_data,
        channel=None,
        channel_url=None,
    ):
        duration_ok, actual_duration, failure = check_duration(
            downloaded_file,
            expected_duration,
            artist,
            song,
            self.events,
        )
        result.duration_verified = duration_ok
        if failure:
            result.reason = failure
            self._save_result(
                state,
                state_lock,
                key,
                "failed",
                url,
                None,
                None,
                output_dir,
                state_filename=self.config.STATE_FILE,
                writer=self._state_writer,
                result=result,
            )
            return result

        silence_ratio = 0.0
        if not self.no_silence_check:
            silence_ratio, _, silence_failure = check_silence(
                downloaded_file,
                artist,
                song,
                self.config,
                self.events,
            )
            result.silence_ratio = silence_ratio
            if silence_failure:
                result.reason = silence_failure
                self._save_result(
                    state,
                    state_lock,
                    key,
                    "failed",
                    url,
                    None,
                    None,
                    output_dir,
                    state_filename=self.config.STATE_FILE,
                writer=self._state_writer,
                    result=result,
                )
                return result

        self.events.on_post_check_summary(
            artist,
            song,
            duration_ok,
            actual_duration,
            silence_ratio,
            not self.no_silence_check,
        )
        if not embed_and_verify(
            downloaded_file,
            song,
            artist,
            url,
            thumbnail,
            fmt,
            musicbrainz_data,
            self.events,
        ):
            result.reason = "Metadata integrity check failed"
            self._save_result(
                state,
                state_lock,
                key,
                "failed",
                url,
                None,
                None,
                output_dir,
                state_filename=self.config.STATE_FILE,
                writer=self._state_writer,
                result=result,
            )
            return result

        md5 = compute_file_hash(downloaded_file)
        result.status = "downloaded"
        result.file_path = downloaded_file
        result.file_size_bytes = downloaded_file.stat().st_size
        result.md5 = md5
        result.musicbrainz_enriched = bool(musicbrainz_data)
        result.album = result.album or (musicbrainz_data or {}).get("album")
        result.year = musicbrainz_data.get("year") if musicbrainz_data else None
        result.genre = musicbrainz_data.get("genre") if musicbrainz_data else None
        result.silence_ratio = silence_ratio
        result.duration_verified = duration_ok
        self._save_result(
            state,
            state_lock,
            key,
            "downloaded",
            url,
            str(downloaded_file),
            md5,
            output_dir,
            fingerprint_verified=result.fingerprint_verified,
            fingerprint_confidence=result.fingerprint_confidence,
            fingerprint_label=result.fingerprint_label,
            state_filename=self.config.STATE_FILE,
                writer=self._state_writer,
            result=result,
            channel=channel,
            channel_url=channel_url,
        )
        # Fold this observation into the live model so later songs in the same
        # run already benefit from the channel that just proved itself.
        if channel:
            self.channel_trust.add(
                channel,
                artist=artist,
                channel_url=channel_url or "",
                verified=bool(result.fingerprint_verified),
            )
        return result

    @staticmethod
    def _iter_entries(data):
        entries = data.get("entries")
        if entries:
            for e in entries:
                if e:
                    yield from MusicDownloader._iter_entries(e)
            return
        yield data

    def _save_result(self, *args, **kwargs):
        self._persist(*args, **kwargs)
        result = kwargs.get("result")
        if result and result.decision_id and self.config.DECISION_CALIBRATION_LOG:
            self._append_decision_event({
                "event": "outcome",
                "decision_id": result.decision_id,
                "artist": result.artist, "song": result.song,
                "initial_id": result.initial_candidate_id, "final_id": result.final_candidate_id,
                "source": result.source, "status": result.status, "reason": result.reason,
                "review": result.decision_needs_review, "stage_ms": result.stage_ms, "queue_ms": result.queue_ms,
                "fingerprint_verified": result.fingerprint_verified, "recording_id": result.recording_id,
            })

    @staticmethod
    def _persist(
        state,
        lock,
        key,
        status,
        url,
        file_path,
        md5,
        output_dir,
        fingerprint_verified=False,
        fingerprint_confidence=0.0,
        fingerprint_label=None,
        preserve_timestamp=False,
        state_filename=None,
        channel=None,
        channel_url=None,
        result=None,
        preserve_fields=None,
        writer=None,
    ):
        MusicDownloader._persist_state(
            state,
            lock,
            key,
            status,
            url,
            file_path,
            md5,
            output_dir,
            fingerprint_verified=fingerprint_verified,
            fingerprint_confidence=fingerprint_confidence,
            fingerprint_label=fingerprint_label,
            preserve_timestamp=preserve_timestamp,
            state_filename=state_filename,
            channel=channel,
            channel_url=channel_url,
            result=result,
            preserve_fields=preserve_fields,
            writer=writer,
        )

    @staticmethod
    def _persist_state(
        state,
        lock,
        key,
        status,
        url,
        file_path,
        md5,
        output_dir,
        fingerprint_verified=False,
        fingerprint_confidence=0.0,
        fingerprint_label=None,
        preserve_timestamp=False,
        state_filename=None,
        channel=None,
        channel_url=None,
        result=None,
        preserve_fields=None,
        writer=None,
    ):
        with lock:
            downloads = state.setdefault("downloads", {})
            existing = downloads.get(key)
            timestamp = (
                existing.get("timestamp")
                if preserve_timestamp and existing and "timestamp" in existing
                else datetime.now(timezone.utc).isoformat()
            )
            entry = {
                "status": status,
                "url": url,
                "file_path": file_path,
                "md5": md5,
                "fingerprint_verified": fingerprint_verified,
                "fingerprint_confidence": fingerprint_confidence,
                "fingerprint_label": fingerprint_label,
                "timestamp": timestamp,
            }
            # Publisher provenance is what makes the learned channel trust model
            # work across runs; keep any previously recorded values on failure
            # paths so a retry does not erase what we already know.
            resolved_channel = channel or (existing or {}).get("channel")
            resolved_channel_url = channel_url or (existing or {}).get("channel_url")
            if resolved_channel:
                entry["channel"] = resolved_channel
            if resolved_channel_url:
                entry["channel_url"] = resolved_channel_url
            # The result carries the full story of the attempt -- which title won,
            # how the heuristic scored it, what Jev/Kev decided about it -- so the
            # run can be audited from the state file alone.
            if result is not None:
                merge_state_detail(entry, existing, state_detail(result), preserve_fields)
            downloads[key] = entry
        # The mutation above is the cheap part and stays under the lock. The
        # write is not: rewriting the whole document and fsyncing it while every
        # other worker waits on this same lock is what turned a 500-song batch
        # into an O(N^2) stall. The writer snapshots under the lock and does the
        # serialisation and I/O on a background thread instead.
        if writer is not None:
            writer.record()
        else:
            save_state(state, output_dir, state_filename)
