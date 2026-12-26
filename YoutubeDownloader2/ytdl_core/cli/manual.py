"""Operations behind the A/B screen. All network and file work runs off the UI thread."""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlsplit

from ..core import MusicDownloader
from ..events import DownloaderEvents
from ..json_io import write_json_atomic
from ..matching import media_id, platform, rule_key
from ..retry_queue import record_retry_queue
from ..scorer import rank_results
from ..search import search_with_variants
from ..state import load_state, save_state
from ..utils import file_matches_hash, sanitize_filename
from .dry_run import preview_search
from .review import _feedback_lock, _regenerate_not_verified, save_feedback
from .tui_events import snapshot


def youtube_url(row):
    code = row.get("id")
    if platform(row) != "youtube" or not re.fullmatch(r"[a-zA-Z0-9_-]{11}", str(code or "")):
        raise ValueError("Elige un candidato de YouTube con un ID válido.")
    return f"https://www.youtube.com/watch?v={code}"


def candidate_url(row):
    source = platform(row)
    if source == "youtube":
        return youtube_url(row)
    if source == "soundcloud" and re.fullmatch(r"[0-9]+", str(row.get("id") or "")):
        return f"https://api.soundcloud.com/tracks/{row['id']}"
    slugs = row.get("public_track") or ""
    if source == "soundcloud" and re.fullmatch(r"[\w-]+/[\w-]+", slugs, re.ASCII):
        return "https://soundcloud.com/" + slugs
    if source == "bandcamp" and re.fullmatch(r"[a-zA-Z0-9-]+/[\w-]+", slugs, re.ASCII):
        artist, track = slugs.split("/")
        return f"https://{artist}.bandcamp.com/track/{track}"
    raise ValueError("Falta un identificador público válido. Pulsa S para buscar otra versión.")


def local_choice(row):
    return dict(
        id=media_id(row),
        title=row.get("source_title") or row.get("matched_title"),
        channel=row.get("channel"),
        source=row.get("source"),
        album=row.get("album"),
        year=row.get("year"),
        duration=row.get("duration_seconds"),
        local=True,
        score=row.get("heuristic_score"),
        dimensions=row.get("decision_dimensions"),
        provider=row.get("decision_provider"),
        gates=row.get("decision_failed_gates"),
        verdict=row.get("decision_probability"),
        acceptance=row.get("acceptance_probability"),
        breakdown=row.get("heuristic_breakdown"),
    )


def more_candidates(pair, args, config, query):
    conf = copy.copy(config)
    conf.DEEP_SEARCH = True
    # Review must be able to find alternatives to an earlier explicit selection.
    conf.SELECTION_RULES = dict(config.SELECTION_RULES)
    key = rule_key(*pair)
    conf.SELECTION_RULES[key] = {
        k: v
        for k, v in conf.SELECTION_RULES.get(key, {}).items()
        if k not in ("accept", "youtube_id")
    }
    opts = copy.copy(args)
    opts.no_cache = True
    opts.max_results = max(12, args.max_results)
    if query.strip():
        search_opts = dict(
            max_results=opts.max_results,
            cookies_browser=args.cookies_browser,
            cookies_file=args.cookies,
            proxy=args.proxy,
            config=conf,
        )
        raw = search_with_variants(*pair, "youtube", search_opts, queries=[query.strip()])
        for entry in raw:
            entry["_source"] = "youtube"
        ranked = rank_results(raw, *pair, None, conf, args.min_duration, args.max_duration)
    else:
        _, ranked, _ = preview_search(*pair, opts, conf)
    return snapshot(ranked)


def compare_clips(rows, path, args, config):
    from ..audio_match import compare_files
    from ..downloader import download_partial
    from ..events import DownloaderEvents

    sources = [None if row.get("local") else candidate_url(row) for row in rows]
    with tempfile.TemporaryDirectory(prefix="ytdl-ab-") as temp:
        files = []
        for url in sources:
            clip = (
                path
                if url is None
                else download_partial(
                    url,
                    Path(temp),
                    DownloaderEvents(),
                    args.cookies_browser,
                    args.cookies,
                    args.proxy,
                    config,
                )
            )
            if not clip:
                raise ValueError("No se pudo obtener el fragmento para comparar.")
            files.append(clip)
        return compare_files(*files, cache=config.CACHE_ENABLED)


def stream_clip(row, args, cancel):
    """Resolve a fresh audio stream. Never use a stored URL as an executable argument."""
    import yt_dlp

    url = candidate_url(row)
    if not shutil.which("ffplay"):
        raise ValueError("Falta ffplay en el PATH.")
    opts = {
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "format": "bestaudio/best",
        "socket_timeout": 10,
        "retries": 1,
        "extractor_retries": 1,
    }
    if args.cookies_browser:
        opts["cookiesfrombrowser"] = (args.cookies_browser,)
    if args.cookies:
        opts["cookiefile"] = str(args.cookies)
    if args.proxy:
        opts["proxy"] = args.proxy
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)
    if cancel.is_set():
        return None
    stream = info.get("url") if info else None
    if not stream or info.get("id") != row["id"] or urlsplit(stream).scheme != "https":
        raise ValueError("La fuente no devolvió audio para ese ID.")
    start = max(0, int((info.get("duration") or row.get("duration") or 0) * 0.3))
    return subprocess.Popen(
        [
            "ffplay",
            "-nodisp",
            "-vn",
            "-autoexit",
            "-loglevel",
            "quiet",
            "-ss",
            str(start),
            "-t",
            str(max(1, min(90, args.review_clip_seconds))),
            "-i",
            stream,
        ],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def file_version(path):
    if not path or not path.is_file():
        return None
    stat = path.stat()
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


class _ReviewEvents(DownloaderEvents):
    def __init__(self, stop):
        self.stop = stop

    def on_download_progress(self, *args):
        if self.stop.is_set():
            raise InterruptedError("Revisión pausada")

    def on_download_retry(self, *args):
        if self.stop.is_set():
            raise InterruptedError("Revisión pausada")


def fetch_selected(args, config, pair, row, folder, fmt, transfers=None):
    events = transfers.events if transfers else None
    if not transfers and (stop := getattr(args, "review_stop", None)):
        events = _ReviewEvents(stop)
    dl = MusicDownloader(
        config=config,
        events=events,
        acoustid_key=args.acoustid_key,
        require_fingerprint=args.fingerprint_mode == "strict",
        force_fingerprint=args.force_fingerprint
        or bool(args.acoustid_key and not args.skip_fingerprint),
        skip_fingerprint=args.skip_fingerprint,
        no_silence_check=args.no_silence_check,
        cookies_browser=args.cookies_browser,
        cookies_file=str(args.cookies) if args.cookies else None,
        proxy=args.proxy,
    )
    entry = dict(
        id=row["id"],
        webpage_url=candidate_url(row),
        title=row.get("title") or pair[1],
        channel=row.get("channel"),
        channel_id=row.get("channel_id"),
        duration=row.get("duration"),
        _source=row.get("source") or "youtube",
        _composite_score=row.get("score") or 0,
        _score_breakdown=row.get("breakdown") or {},
        # The user just chose the edition. Explicit recording requirements,
        # contradictory fingerprints and strict mode are still enforced.
        _edition_risk=False,
        _required_recording=row.get("required_recording"),
        _language_required=row.get("language_required"),
        _decision_provider=row.get("provider") or "manual",
        _decision_dimensions=row.get("dimensions") or {},
        _decision_probability=row.get("verdict"),
        _decision_failed_gates=row.get("gates") or [],
        _acceptance_probability=row.get("acceptance"),
        _fp_risk=True,
    )
    return dl.download_selected(*pair, entry, folder, fmt, args.quality, transfers=transfers)


@contextmanager
def stage_choice(args, config, pair, row, target, transfers=None):
    """Only yield a complete, verified recording from a private staging folder."""
    if args.dry_run or args.verify:
        raise ValueError("Este modo no permite descargas.")
    root = args.output.resolve()
    key = "::".join(pair)
    fmt = target.suffix.lower().lstrip(".")
    if fmt not in config.SUPPORTED_FORMATS:
        raise ValueError("Formato no compatible.")
    with tempfile.TemporaryDirectory(dir=root, prefix=".ytdl-stage-") as tmp:
        folder = Path(tmp)
        result = fetch_selected(args, config, pair, row, folder, fmt, transfers)
        path = result.file_path
        entry = load_state(folder, config.STATE_FILE)["downloads"].get(key, {})
        if (
            not result.ok
            or not result.duration_verified
            or result.final_candidate_id != row["id"]
            or media_id(entry) != row["id"]
            or not path
            or path.is_symlink()
            or not path.resolve().is_relative_to(folder)
            or not path.is_file()
            or not result.md5
            or not file_matches_hash(path, result.md5)
        ):
            raise ValueError(
                result.reason or "La descarga no superó la verificación del ID o archivo."
            )
        entry.update(
            file_path=str(target),
            selection_snapshot=row.get("training"),
            status="verified",
            human_verified=True,
            decision_needs_review=False,
            reviewed_media=platform(row) + ":" + row["id"],
            album=row.get("album"),
            year=row.get("year"),
            channel_id=row.get("channel_id"),
        )
        yield result, path, entry


def install_choice(args, config, pair, row, old, version):
    """Stage first, preserve the original, then publish the file, state and human choice."""
    if args.dry_run or args.verify:
        raise ValueError("La simulación y la verificación no descargan audio.")
    candidate_url(row)
    root = args.output.resolve()
    key = "::".join(pair)
    state_path = root / config.STATE_FILE
    target = (
        Path(old["file_path"])
        if old.get("file_path")
        else root / sanitize_filename(pair[0]) / f"{sanitize_filename(pair[1])}.{args.format}"
    )
    fmt = target.suffix.lower().lstrip(".")
    if (
        target.is_symlink()
        or not target.resolve().is_relative_to(root)
        or fmt not in config.SUPPORTED_FORMATS
    ):
        raise ValueError(
            "La ruta de destino no pertenece a esta biblioteca o el formato es incompatible."
        )
    target = target.resolve()
    if target.exists() and version is None:
        raise ValueError("Ya existe un archivo en el destino. Actualiza la biblioteca.")

    def checked_state():
        if state_path.exists():
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
        else:
            state = {"downloads": {}}
        if state.get("downloads", {}).get(key, {}) != old or file_version(target) != version:
            raise ValueError("La ficha o el archivo cambió. Actualiza con F5.")
        return state

    stop = getattr(args, "review_stop", None)

    def check_stop():
        if stop is not None and stop.is_set():
            raise InterruptedError("Cambio guardado para reanudar.")

    check_stop()
    checked_state()
    if version and old.get("md5") and not file_matches_hash(target, old["md5"]):
        raise ValueError("El archivo cambió desde la última verificación.")
    # Network, validation and backup copying must not block votes on other songs.
    with stage_choice(args, config, pair, row, target) as (result, path, entry):
        check_stop()
        checked_state()
        if token := getattr(args, "review_download_id", None):
            entry["review_download_id"] = token
        backup = None
        if version:
            backups = root / ".ytdl-backups"
            backups.mkdir(exist_ok=True)
            if not backups.resolve().is_relative_to(root):
                raise ValueError("Directorio de copias fuera de la biblioteca.")
            dest = Path(tempfile.mkdtemp(dir=backups, prefix="original-"))
            backup = dest / target.name
            shutil.copy2(target, backup)
            write_json_atomic(dest / "registro.json", {key: old})
        target.parent.mkdir(parents=True, exist_ok=True)
        with _feedback_lock:
            check_stop()
            state = checked_state()
            previous = state["downloads"].get(key)
            state["downloads"][key] = entry
            if backup:
                os.replace(path, target)
            else:
                # Exclusive creation prevents replacing an unrelated file.
                os.link(path, target)
            try:
                save_state(state, root, config.STATE_FILE)
                save_feedback(
                    config,
                    dict(
                        artist=pair[0],
                        song=pair[1],
                        entry=entry,
                        key=key,
                        pin_youtube=platform(row) == "youtube",
                    ),
                    True,
                )
            except Exception:
                if backup:
                    os.replace(backup, target)
                else:
                    target.unlink()
                if previous is None:
                    del state["downloads"][key]
                else:
                    state["downloads"][key] = previous
                save_state(state, root, config.STATE_FILE)
                raise
            result.file_path = target
            warnings = []
            try:
                _regenerate_not_verified(root, {}, config.STATE_FILE)
                stats = record_retry_queue(root, [result])
                if stats.get("warning"):
                    warnings.append(stats["warning"])
            except (ValueError, OSError) as exc:
                warnings.append(str(exc))
            return entry, backup, warnings
