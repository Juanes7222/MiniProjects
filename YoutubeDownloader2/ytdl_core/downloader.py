"""
yt-dlp download execution with retry logic and partial downloads.

Provides the low-level ``execute_download`` function that wraps yt-dlp's
``extract_info`` with configurable retries, disk-full detection, and
progress hooks.  Also contains ``download_partial`` for the short clips
used by fingerprint verification.
"""

from __future__ import annotations

import hashlib
import shutil
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional
from uuid import uuid4

import yt_dlp
from yt_dlp.utils import DownloadError, ExtractorError

from .config import Config
from .events import DownloaderEvents
from .ratelimit import full_jitter_backoff, is_rate_limit_error
from .state import save_state
from .utils import migrate_legacy_audio_path, sanitize_filename
from .ytdlp_options import build_ytdlp_base_opts, make_progress_hook, resolve_downloaded_file


def _download_section(seconds: int) -> Callable[[dict, Any], tuple[dict[str, float], ...]]:
    def resolve_section(_info: dict, _downloader: Any) -> tuple[dict[str, float], ...]:
        return ({"start_time": 0.0, "end_time": float(seconds)},)

    return resolve_section


# Failures that will never succeed on a retry: the media itself is unavailable
# or protected. Retrying these only burns the budget before falling through to
# the next candidate, so the caller is told to move on immediately.
_FATAL_ERROR_MARKERS = (
    "drm protected",
    "private video",
    "video is private",
    "video unavailable",
    "members-only",
    "this video is not available",
    "removed by the uploader",
    "account associated with this video has been terminated",
    "http error 403",
    "http error 404",
    "sign in to confirm your age",
    "unsupported url",
    "requested format is not available",
)


def is_fatal_download_error(message: str) -> bool:
    """True when *message* describes a failure that retrying cannot fix.

    A dead URL is usually a dead *candidate* rather than a transient fault: DRM
    rips and removed videos fail identically on every attempt. Recognising that
    lets the caller fall through to the next candidate immediately instead of
    spending the whole budget on a URL that was never going to work.

    Note what is deliberately absent: rate limiting. A 429 is the opposite of
    fatal -- it means wait and try again -- so it must never short-circuit the
    retry loop.
    """
    if not message:
        return False
    lowered = message.lower()
    if is_rate_limit_error(lowered):
        return False
    return any(marker in lowered for marker in _FATAL_ERROR_MARKERS)


def execute_download(
    url: str,
    output_dir: Path,
    fmt: str,
    quality: str,
    artist: str,
    song: str,
    events: DownloaderEvents,
    config: Config,
    stop_event: threading.Event,
    state: Optional[dict] = None,
    state_lock: Optional[threading.Lock] = None,
    cookies_browser: Optional[str] = None,
    cookies_file: Optional[str] = None,
    proxy: Optional[str] = None,
    timings: dict[str, float] | None = None,
) -> tuple[Optional[Path], str]:
    """
    Download a single URL via yt-dlp with retry and post-download resolution.

    Returns
    -------
    (downloaded_file_or_None, last_error_string)

    On disk-full (errno 28) the caller should persist state and return
    early — this function sets *stop_event* but does NOT persist state
    itself (to avoid double-persists).
    """
    safe_artist = sanitize_filename(artist)
    safe_song = sanitize_filename(song)
    target_file = migrate_legacy_audio_path(output_dir / safe_artist / f"{safe_song}.{fmt}")
    output_template = target_file.with_suffix(".%(ext)s")
    if config.RESUME_DOWNLOADS:
        # A title can map to different recordings or streams on successive
        # runs. Never append bytes from one candidate/format to another.
        key = "\0".join((artist, song, url, fmt, quality))
        digest = hashlib.sha256(key.encode()).hexdigest()[:32]
        partials = output_dir / ".ytdl-parts"
        output_template = partials / f"{digest}.%(format_id)s.%(ext)s"
    progress_hook = make_progress_hook(events, artist, song)
    ydl_opts = build_ytdlp_base_opts(
        output_dir=output_dir,
        fmt=fmt,
        quality=quality,
        quiet=True,
        no_warnings=True,
        progress_hook=progress_hook,
        cookies_browser=cookies_browser,
        cookies_file=cookies_file,
        proxy=proxy,
        enable_remote_components=True,
        youtube_player_clients=list(config.YOUTUBE_PLAYER_CLIENTS),
        noplaylist=True,
        output_template=output_template,
        embed_thumbnail=False,
        # Without this the builder falls back to module-level defaults, so every
        # config override -- fragment concurrency, aria2c, retry counts -- would
        # be silently ignored for the one call that actually downloads the file.
        config=config,
        on_step=lambda message: events.on_info(message),
    )

    if config.RESUME_DOWNLOADS:
        ydl_opts.update(continuedl=True, nopart=False, skip_unavailable_fragments=False)
        offsets = {p.name: p.stat().st_size for p in partials.glob(f"{digest}.*.part")}

        def resume_progress(event):
            if event.get("status") == "downloading":
                offset = offsets.pop(Path(event.get("tmpfilename") or "").name, 0)
                if offset and (event.get("downloaded_bytes") or 0) > offset:
                    events.on_partial_resume(artist, song, offset)

        if offsets:
            ydl_opts["progress_hooks"].append(resume_progress)

    downloaded_file: Optional[Path] = None
    last_error = ""
    if timings is not None:

        def transfer(event):
            if event.get("status") == "finished" and isinstance(event.get("elapsed"), (int, float)):
                timings["transfer"] = round(timings.get("transfer", 0) + event["elapsed"] * 1000, 2)

        started = {}

        def processor(event):
            name = event.get("postprocessor")
            if event.get("status") == "started":
                started[name] = time.monotonic()
            elif event.get("status") == "finished" and name in started:
                timings["conversion"] = round(
                    timings.get("conversion", 0) + (time.monotonic() - started.pop(name)) * 1000, 2
                )

        ydl_opts["progress_hooks"].append(transfer)
        ydl_opts["postprocessor_hooks"] = [processor]

    for attempt in range(1, config.RETRY_ATTEMPTS + 1):
        if stop_event.is_set():
            break
        if attempt > 1:
            resume = getattr(events, "on_download_resume", None)
            if resume:
                resume(artist, song)
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info_dict = ydl.extract_info(url, download=True)
                if info_dict:
                    source_file = Path(ydl.prepare_filename(info_dict))
                    if config.RESUME_DOWNLOADS:
                        # Only publish a converted file. A .part or raw stream
                        # must never be taken for a finished recording.
                        converted = source_file.with_suffix("." + fmt)
                        if converted.is_file() and converted.stat().st_size:
                            target_file.parent.mkdir(parents=True, exist_ok=True)
                            converted.replace(target_file)
                            downloaded_file = target_file
                        else:
                            last_error = "Converted file missing"
                    else:
                        downloaded_file = resolve_downloaded_file(source_file, fmt)

            if downloaded_file and downloaded_file.exists():
                break

        except DownloadError as exc:
            last_error = f"DownloadError: {exc}"
        except ExtractorError as exc:
            last_error = f"ExtractorError: {exc}"
        except OSError as exc:
            if exc.errno == 28:
                events.on_disk_full()
                stop_event.set()
                if state is not None and state_lock is not None:
                    with state_lock:
                        save_state(state, output_dir, config.STATE_FILE)
                last_error = "Disk full"
                return None, last_error
            last_error = f"OSError: {exc}"
        except Exception as exc:
            last_error = f"{type(exc).__name__}: {exc}"

        if is_fatal_download_error(last_error):
            break

        if attempt < config.RETRY_ATTEMPTS:
            # Full jitter. A deterministic backoff re-synchronises every worker
            # that failed at the same moment, so the retry storm is what keeps a
            # struggling service down -- the exact thing the backoff was meant
            # to prevent.
            wait = full_jitter_backoff(
                attempt,
                base=config.RETRY_BACKOFF_BASE,
                cap=config.RETRY_BACKOFF_CAP,
            )
            events.on_download_retry(artist, song, attempt, config.RETRY_ATTEMPTS, last_error, wait)
            before = time.monotonic()
            interrupted = stop_event.wait(wait)
            if timings is not None:
                timings["backoff"] = round(
                    timings.get("backoff", 0) + (time.monotonic() - before) * 1000, 2
                )
            if interrupted:
                break

    if downloaded_file is None or not downloaded_file.exists():
        return None, last_error

    return downloaded_file, ""


def download_partial(
    url: str,
    output_dir: Path,
    events: DownloaderEvents,
    cookies_browser: Optional[str] = None,
    cookies_file: Optional[str] = None,
    proxy: Optional[str] = None,
    config: Optional[Config] = None,
) -> Optional[Path]:
    """
    Download a short partial clip for fingerprint verification.

    Returns the path to the partial MP3, or ``None`` on failure.
    """
    token = uuid4().hex[:8]
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    config = config or Config()

    partial_base = output_dir / f"_partial_{token}"
    expected_mp3 = partial_base.with_suffix(".mp3")

    ydl_opts: Any = {
        "format": "bestaudio[ext=m4a]/bestaudio[ext=webm]/bestaudio/best",
        "outtmpl": str(partial_base) + ".%(ext)s",
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "noplaylist": True,
        "ignoreerrors": False,
        "socket_timeout": 30,
        "retries": 5,
        "fragment_retries": 5,
        "extractor_retries": 5,
        "download_ranges": _download_section(config.PARTIAL_DOWNLOAD_SECONDS),
        "force_keyframes_at_cuts": True,
        "postprocessor_args": {
            "ExtractAudio+ffmpeg": ["-t", str(config.PARTIAL_DOWNLOAD_SECONDS)],
        },
        "postprocessors": [
            {
                "key": "FFmpegExtractAudio",
                "preferredcodec": "mp3",
                "preferredquality": "128",
            }
        ],
        "remote_components": ["ejs:github"],
    }
    if config.YOUTUBE_PLAYER_CLIENTS:
        ydl_opts["extractor_args"] = {
            "youtube": {"player_client": list(config.YOUTUBE_PLAYER_CLIENTS)}
        }

    node_path = shutil.which("node")
    if node_path:
        ydl_opts["js_runtimes"] = {"node": {"path": node_path}}

    if cookies_browser:
        ydl_opts["cookiesfrombrowser"] = (cookies_browser,)
    if cookies_file:
        ydl_opts["cookiefile"] = str(cookies_file)
    if proxy:
        ydl_opts["proxy"] = proxy

    hook = make_progress_hook(events, "Partial", url)
    ydl_opts["progress_hooks"] = [hook]

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info = ydl.extract_info(url, download=True)
            if not info:
                return None

            source_file = Path(ydl.prepare_filename(info))
            final_mp3 = source_file.with_suffix(".mp3")

            if final_mp3.exists():
                return final_mp3

            if expected_mp3.exists():
                return expected_mp3

            for candidate in sorted(
                output_dir.glob(f"_partial_{token}.*"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            ):
                if candidate.exists():
                    return candidate

    except Exception:
        return None

    return None
