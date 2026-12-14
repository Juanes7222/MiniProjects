"""
ytdl_core CLI — Rich terminal interface for MusicDownloader.

This package is the ONLY place where Rich, argparse, and sys.exit() appear.
It implements RichEvents(DownloaderEvents) to translate every library callback
into formatted terminal output, then wires everything together in main().

Entry point (after ``pip install ytdl-core[cli]``):

    ytdl --file songs.json --quality 320 --musicbrainz
    python -m ytdl_core.cli_entry --file songs.json --acoustid-key KEY

Submodules
----------
arg_parser   – argparse definitions (``parse_args``)
rich_ui      – ``RichEvents(DownloaderEvents)`` implementation
dry_run      – dry-run preview table
interactive  – keyboard/input candidate selection + ffplay preview
review       – interactive manual review of unverified files
"""

from __future__ import annotations

import atexit
import json
import sys
import threading
from pathlib import Path
from typing import TYPE_CHECKING

from ..config import Config
from ..core import MusicDownloader
from ..decider_server import DeciderServerError, DeciderServerManager
from ..kev_server import KevServerError, KevServerManager
from ..result import DownloadResult
from ..fingerprint import configure_fpcalc
from ..utils import check_ffmpeg
from ..cache import caches

if TYPE_CHECKING:
    from rich.console import Console


def __getattr__(name: str):
    if name == "parse_args":
        from .arg_parser import parse_args

        return parse_args

    if name == "RichEvents":
        from .rich_ui import RichEvents

        return RichEvents
    raise AttributeError(name)


def report_unverified(console: "Console", results: list[DownloadResult], output_dir: Path) -> None:
    """Merge into not_verified.json the downloaded songs that AcoustID could
    not confirm (keyed by artist::song), and show a block listing them so the
    user can review them manually. Never clobbers previous runs."""
    from rich.panel import Panel

    unverified = [
        r for r in results if r.decision_needs_review or (r.status in ("downloaded", "verified") and not r.fingerprint_verified)
    ]
    if not unverified:
        return

    out_file = Path(output_dir) / "not_verified.json"
    out_file.parent.mkdir(parents=True, exist_ok=True)
    merged: dict[str, dict] = {}
    if out_file.exists():
        try:
            with out_file.open("r", encoding="utf-8") as fh:
                for entry in json.load(fh):
                    key = f"{entry.get('artist')}::{entry.get('song')}"
                    merged[key] = entry
        except (json.JSONDecodeError, OSError):
            pass
    for r in unverified:
        key = f"{r.artist}::{r.song}"
        merged[key] = {
            "artist": r.artist,
            "song": r.song,
            "file_path": str(r.file_path) if r.file_path else None,
            "fingerprint": r.fingerprint_label or "not attempted",
            "composite_score": r.composite_score,
            "reason": r.reason,
            "suspect": r.decision_needs_review,
        }
    data = list(merged.values())
    with out_file.open("w", encoding="utf-8") as fh:
        json.dump(data, fh, indent=2, ensure_ascii=False)

    console.print(
        Panel(
            f"[yellow]{len(data)} songs need review or fingerprint verification.[/yellow]\n"
            f"Full list saved to: [cyan]{out_file.resolve()}[/cyan]\n\n"
            + "\n".join(
                f"  - [bold]{r.artist} -- {r.song}[/bold] ({r.fingerprint_label or 'not attempted'})"
                for r in unverified[:25]
            )
            + (f"\n  ... and {len(unverified) - 25} more" if len(unverified) > 25 else ""),
            title="[bold yellow] Fingerprint Not Verified[/bold yellow]",
            border_style="yellow",
        )
    )


def main() -> None:
    from rich.console import Console
    from rich.panel import Panel

    from ..retry_queue import (
        RetryQueueError,
        load_retry_details,
        queue_path,
        read_retry_queue,
        record_retry_queue,
    )
    from .action_summary import print_action_summary
    from .arg_parser import parse_args
    from .dry_run import dry_run_table
    from .interactive import make_interactive_confirm, make_interactive_selector
    from .rich_ui import RichEvents

    # Force UTF-8 output so non-ASCII metadata (emoji, accented titles, etc.)
    # never raises UnicodeEncodeError when stdout is redirected or codepage-limited.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            reconfigure(encoding="utf-8", errors="replace")

    if sys.argv[1:] in ([], ["--tui"]) and sys.stdin.isatty() and sys.stdout.isatty():
        try:
            from .tui_start import Launcher
        except ModuleNotFoundError as exc:
            raise SystemExit(
                f"Falta {exc.name}. Instala el panel con pip install -e .[tui]"
            ) from exc
        args = Launcher().run()
        if args is None:
            return
    else:
        args = parse_args()
    tui = getattr(args, "tui", False)
    quiet = getattr(args, "quiet", False)
    if tui:
        if not sys.stdin.isatty() or not sys.stdout.isatty():
            raise SystemExit("--tui requiere una terminal interactiva.")
        try:
            from .tui import Dashboard
            from .tui_events import TerminalEvents
        except ModuleNotFoundError as exc:
            raise SystemExit(f"Falta {exc.name}. Instala el panel con pip install -e .[tui]") from exc
    config = Config()
    config.ADAPT_WORKERS = not getattr(args, "fixed_workers", False)
    config.PERFORMANCE_HISTORY = not getattr(args, "no_performance_history", False)
    config.DEEP_SEARCH = getattr(args, "deep_search", False)
    try:
        if getattr(args, "selection_rules", None):
            from ..matching import load_rules
            config.SELECTION_RULES_PATH = str(args.selection_rules)
            config.SELECTION_RULES = load_rules(args.selection_rules)
        if getattr(args, "selection_ranker", None):
            from ..learned import load_ranker
            config.SELECTION_RANKER = load_ranker(args.selection_ranker)
        config.COMPARE_FINALISTS = getattr(args, "compare_finalists", False)
        if getattr(args, "artist_index", None):
            from ..discography import load_index
            config.ARTIST_INDEX = load_index(args.artist_index)
        if getattr(args, "acceptance_calibration", None):
            from ..learned import load_acceptance
            config.ACCEPTANCE_CALIBRATION = load_acceptance(args.acceptance_calibration)
        if getattr(args, "language_model", None):
            if not args.language_model.is_dir():
                raise ValueError("Expected a local faster-whisper directory")
            config.LANGUAGE_MODEL=str(args.language_model)
        if getattr(args, "audio_models", None):
            folder = args.audio_models.resolve()
            for name in ("hdemucs_high_trained.pt", "whisper-small/model.bin", "whisper-small/tokenizer.json"):
                if not (folder / name).is_file():
                    raise ValueError(f"Missing audio model file: {name}")
            if args.audio_python and not args.audio_python.is_file():
                raise ValueError("Missing audio interpreter")
            config.AUDIO_MODELS = str(folder)
            config.AUDIO_PYTHON = str(args.audio_python.resolve()) if args.audio_python else ""
            config.AUDIO_LANGUAGE = (args.audio_language or "").lower()
    except (OSError,TypeError,ValueError,KeyError) as exc:
        raise SystemExit(f"Selection options: {exc}") from exc
    if getattr(args, "decision_questions", None):
        config.DECISION_MAX_QUESTIONS = args.decision_questions

    log_fh = None
    if args.log_file:
        args.log_file.parent.mkdir(parents=True, exist_ok=True)
        log_fh = args.log_file.open("w", encoding="utf-8")
        console = Console(record=True, file=log_fh)
    else:
        console = Console(quiet=True) if quiet else Console()

    if getattr(args, "compare_audio", None) or getattr(args, "performance", False):
        import sqlite3
        import subprocess
        from ..audio_match import compare_files, describe
        from ..performance import print_history

        try:
            if args.compare_audio:
                console.print(
                    describe(compare_files(*args.compare_audio, cache=not args.no_cache)),
                    markup=False,
                )
            else:
                print_history(args.output, config.SELECTION_RULES, console)
        except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
            raise SystemExit(f"No se pudo completar la consulta · {exc}") from exc
        finally:
            if log_fh:
                log_fh.close()
        return

    if getattr(args, "audit_library", False):
        from ..library_audit import audit_report
        from ..json_io import write_json_atomic

        try:
            state = json.loads((args.output / config.STATE_FILE).read_text(encoding="utf-8-sig"))
            if not isinstance(state, dict) or not isinstance(state.get("downloads"), dict):
                raise ValueError("El estado de descarga no es válido.")
            report = audit_report(state, config.SELECTION_RULES)
            target = args.output / "selection_audit.json"
            write_json_atomic(target, report)
            console.print(
                f"{report['inspected']} registros · {report['flagged']} para revisar · {target}",
                markup=False,
            )
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Auditoría incompleta · {exc}") from exc
        finally:
            if log_fh:
                log_fh.close()
        return

    check_ffmpeg(console)

    # Resolved once, through the same helper the library uses, so the banner and
    # the downloader cannot disagree about whether fingerprinting is available.
    fpcalc_path = configure_fpcalc()
    if not fpcalc_path:
        console.print(
            Panel(
                "[yellow]fpcalc (Chromaprint) not found. "
                "Audio fingerprint verification is disabled.[/yellow]\n\n"
                "  Ubuntu/Debian : sudo apt install libchromaprint-tools\n"
                "  macOS         : brew install chromaprint\n"
                "  Windows       : https://acoustid.org/chromaprint\n\n"
                "The --acoustid-key flag will be ignored until fpcalc is installed.",
                title="[bold yellow] fpcalc Not Found[/bold yellow]",
                border_style="yellow",
            )
        )

    songs: dict[str, list[str]]
    pairs: list[tuple[str, str]]
    try:
        if args.retry:
            retry_file = queue_path(args.output)
            if not retry_file.is_file():
                console.print(
                    Panel(
                        f"[red]Retry queue not found:[/red] {retry_file}",
                        title="[bold red] Retry Queue[/bold red]",
                        border_style="red",
                    )
                )
                if log_fh:
                    log_fh.close()
                raise SystemExit(1)
            try:
                songs, warning = read_retry_queue(args.output)
            except RetryQueueError as error:
                console.print(f"[red]{error}[/red]")
                raise SystemExit(1) from error
            if warning:
                console.print(f"[yellow]{warning}[/yellow]")
            pairs = [(artist, song) for artist, song_list in songs.items() for song in song_list]
        elif args.url:
            songs = {}
            pairs = []
        elif args.file:
            with args.file.open("r", encoding="utf-8") as fh:
                file_songs: dict[str, list[str]] = json.load(fh)
            songs = {
                str(artist): [str(song) for song in (lst or [])]
                for artist, lst in file_songs.items()
            }
            pairs = [(artist, song) for artist, lst in songs.items() for song in (lst or [])]
        else:
            data_songs: dict[str, list[str]] = json.loads(args.data)
            songs = {
                str(artist): [str(song) for song in (lst or [])]
                for artist, lst in data_songs.items()
            }
            pairs = [(artist, song) for artist, lst in songs.items() for song in (lst or [])]
    except (json.JSONDecodeError, OSError) as exc:
        console.print(
            Panel(
                f"[red]{exc}[/red]",
                title="[bold red] Input Error[/bold red]",
                border_style="red",
            )
        )
        sys.exit(1)

    if args.retry and not songs:
        console.print(
            Panel(
                "[green]No pending retries.[/green]",
                title="[bold green] Retry Queue[/bold green]",
                border_style="green",
            )
        )
        if log_fh:
            log_fh.close()
        return

    total = len(pairs)

    acoustid_status = (
        f"enabled ({Path(fpcalc_path).name})"
        if (args.acoustid_key and fpcalc_path)
        else "disabled"
        if not args.acoustid_key
        else "key provided but fpcalc not found"
    )
    console.print(
        Panel(
            f"[bold]Output dir:[/bold] {args.output.resolve()}\n"
            f"[bold]Format:[/bold] {args.format} @ {args.quality} kbps\n"
            f"[bold]Workers:[/bold] {args.workers} | "
            f"[bold]Total songs:[/bold] {total}\n"
            f"[bold]Sources:[/bold] {' -> '.join(args.sources)}\n"
            f"[bold]MusicBrainz:[/bold] {'enabled' if args.musicbrainz else 'disabled'} | "
            f"[bold]Dry run:[/bold] {'yes' if args.dry_run else 'no'}\n"
            f"[bold]AcoustID:[/bold] {acoustid_status}\n"
            f"[bold]Fingerprint:[/bold] "
            f"{'strict (download blocked unless confirmed)' if args.fingerprint_mode == 'strict' else 'lenient (report unverified)'}\n"
            f"[bold]Decision provider:[/bold] "
            f"{'Kev' if args.kev else 'Jev' if args.jev else 'Decider' if args.decider else 'heuristic'} | "
            f"[bold]Threshold:[/bold] "
            f"{args.decision_threshold:.2f} | "
            f"[bold]Runs:[/bold] "
            f"{args.decision_runs}\n"
            f"[bold]Silence check:[/bold] "
            f"{'disabled' if args.no_silence_check else 'enabled'} | "
            f"[bold]Score threshold:[/bold] {args.score_threshold}",
            title="[bold cyan] YT Music Downloader v2.0[/bold cyan]",
            border_style="cyan",
        )
    )

    from ..utils import normalize_title

    config.ARTIST_REPERTOIRE = {normalize_title(a): titles for a, titles in songs.items()}
    if tui and (args.dry_run or args.review):
        try:
            Dashboard(args, config, songs, TerminalEvents(), None, log_fh).run()
        finally:
            if log_fh:
                log_fh.close()
        return
    if args.dry_run:
        dry_run_table(console, pairs, args, config)
        if log_fh:
            log_fh.close()
        return

    from ..events import DownloaderEvents

    events: DownloaderEvents
    if tui:
        events = TerminalEvents()
    elif quiet and not log_fh:
        events = DownloaderEvents()
    else:
        events = RichEvents(
            console,
            args.score_threshold,
            config,
            decision_threshold=args.decision_threshold,
        )

    kev_manager = None
    if args.kev:
        kev_manager = KevServerManager(
            root=args.kev_dir,
            run=args.kev_run,
            url=args.kev_url,
            port=args.kev_port,
            startup_timeout=args.kev_startup_timeout,
            update=not args.kev_skip_update,
            low_memory=getattr(args, "kev_low_memory", False),
            insist_fused=getattr(args, "kev_fused", None),
            probe_budget_seconds=config.DECISION_PROBE_BUDGET_SECONDS,
            on_step=events.on_info,
        )
        try:
            kev_manager.start()
        except KevServerError as exc:
            kev_manager.stop()
            console.print(
                Panel(
                    f"[red]{exc}[/red]",
                    title="[bold red] Kev Setup Failed[/bold red]",
                    border_style="red",
                )
            )
            if log_fh:
                log_fh.close()
            sys.exit(1)
        atexit.register(kev_manager.stop)

    decider_manager = None
    if args.decider:
        decider_manager = DeciderServerManager(
            root=args.decider_dir,
            run=args.decider_run,
            url=args.decider_url,
            port=args.decider_port,
            startup_timeout=args.decider_startup_timeout,
            package=args.decider_package,
            install=not args.decider_skip_install,
            device=args.decider_device,
            graph_t_buckets=args.decider_graphs_t,
            graph_b_buckets=args.decider_graphs_b,
            insist_kernels=getattr(args, "decider_kernels", None),
            probe_budget_seconds=config.DECISION_PROBE_BUDGET_SECONDS,
            max_questions=config.DECISION_MAX_QUESTIONS,
            on_step=events.on_info,
        )
        try:
            decider_manager.start()
        except DeciderServerError as exc:
            decider_manager.stop()
            console.print(
                Panel(
                    f"[red]{exc}[/red]",
                    title="[bold red] Decider Setup Failed[/bold red]",
                    border_style="red",
                )
            )
            if log_fh:
                log_fh.close()
            sys.exit(1)
        atexit.register(decider_manager.stop)

    if args.interactive:
        assert isinstance(events, RichEvents)
        stop_event = threading.Event()
        events.confirm_fn = make_interactive_confirm(
            console,
            threading.Lock(),
            threading.Lock(),
            stop_event,
        )

    if args.select:
        assert isinstance(events, RichEvents)
        stop_event = threading.Event()
        search_opts = {
            "max_results": args.max_results,
            "cookies_browser": args.cookies_browser,
            "cookies_file": str(args.cookies) if args.cookies else None,
            "proxy": args.proxy,
        }
        events.selector_fn = make_interactive_selector(
            console,
            threading.Lock(),
            threading.Lock(),
            stop_event,
            preview=args.preview or args.video_preview,
            video_preview=args.video_preview,
            preview_seconds=args.preview_seconds,
            search_opts=search_opts,
            pause_progress=events.suspend_progress,
            resume_progress=events.resume_progress,
            events=events,
        )

    import musicbrainzngs as _mbz

    if args.musicbrainz:
        # MusicBrainz rejects requests without a descriptive User-Agent. The name
        # and version live in one config field; this used to be a second,
        # slightly different hardcoded copy.
        from ..metadata import _app_name_version

        _mbz_name, _mbz_version = _app_name_version(config)
        _mbz.set_useragent(_mbz_name, _mbz_version)

    require_fingerprint = args.fingerprint_mode == "strict"
    force_fingerprint = args.force_fingerprint or (
        args.fingerprint_mode == "lenient" and bool(args.acoustid_key) and not args.skip_fingerprint
    )

    # Pipeline / cache overrides are applied to the config before the downloader
    # reads it, so the stage sizes, the fingerprint semaphore and the cache all
    # agree on one set of numbers.
    if getattr(args, "no_pipeline", False):
        config.PIPELINE_ENABLED = False
    if getattr(args, "fingerprint_concurrency", None):
        config.FP_CONCURRENCY = max(1, int(args.fingerprint_concurrency))
    if getattr(args, "decision_timeout", None):
        config.DECISION_TIMEOUT_SECONDS = max(1, int(args.decision_timeout))
    if getattr(args, "decision_questions", None):
        config.DECISION_MAX_QUESTIONS = max(1, int(args.decision_questions))
    if getattr(args, "decision_in_flight", None):
        config.DECISION_MAX_IN_FLIGHT = max(1, int(args.decision_in_flight))
    if getattr(args, "decision_calibration_log", None):
        config.DECISION_CALIBRATION_LOG = str(args.decision_calibration_log)
    stage_workers = getattr(args, "stage_workers", None) or []
    for attribute, value in zip(
        ("SEARCH_WORKERS", "VERIFY_WORKERS", "DOWNLOAD_WORKERS", "POST_WORKERS"), stage_workers
    ):
        setattr(config, attribute, max(1, int(value)))
    if getattr(args, "no_cache", False):
        config.CACHE_ENABLED = False
        caches.disable()
    if getattr(args, "use_aria2c", False):
        config.USE_ARIA2C = True
    if getattr(args, "fragment_concurrency", None):
        config.FRAGMENT_CONCURRENCY = max(1, int(args.fragment_concurrency))

    try:
        dl = MusicDownloader(
            config=config,
            events=events,
            acoustid_key=args.acoustid_key,
            force_fingerprint=force_fingerprint,
            skip_fingerprint=args.skip_fingerprint,
            require_fingerprint=require_fingerprint,
            no_silence_check=args.no_silence_check,
            score_threshold=args.score_threshold,
            sources=args.sources,
            workers=args.workers,
            delay=tuple(args.delay),
            max_results=args.max_results,
            fuzzy_threshold=args.fuzzy_threshold,
            max_duration=args.max_duration,
            min_duration=args.min_duration,
            musicbrainz=args.musicbrainz,
            cookies_browser=args.cookies_browser,
            cookies_file=str(args.cookies) if args.cookies else None,
            proxy=args.proxy,
            use_jev=args.jev,
            use_kev=args.kev,
            use_decider=args.decider,
            decision_threshold=args.decision_threshold,
            decision_runs=args.decision_runs,
            kev_url=args.kev_url,
            kev_model=args.kev_model,
            decider_url=args.decider_url,
            decider_model=args.decider_model,
            channel_search=not args.no_channel_search,
        )
    except (RuntimeError, ValueError) as error:
        console.print(f"[red]{error}[/red]")
        raise SystemExit(1) from error

    if getattr(args, "backfill_channels", False):
        from ..channels import backfill_channels as _backfill
        from ..state import load_state as _load_state
        from ..state import save_state as _save_state

        _state = _load_state(args.output, config.STATE_FILE)
        console.print("[dim]Resolving channel provenance for past downloads...[/dim]")
        _enriched = _backfill(
            _state,
            {
                "cookies_browser": args.cookies_browser,
                "cookies_file": str(args.cookies) if args.cookies else None,
                "proxy": args.proxy,
            },
        )
        if _enriched:
            _save_state(_state, args.output, config.STATE_FILE)
        console.print(f"[dim]Backfilled channel data for {_enriched} entries.[/dim]")
        dl._load_channel_trust(_state)

    if tui:
        try:
            assert isinstance(events, TerminalEvents)
            Dashboard(args, config, songs, events, dl, log_fh).run()
        finally:
            if log_fh:
                log_fh.close()
        return

    if getattr(args, "verify", False) or getattr(args, "repair", False):
        if getattr(args, "repair", False):
            console.print(
                "[dim italic]Entering Repair Mode: Auditing library before re-download...[/dim italic]"
            )

        all_results = dl.verify_library(
            songs=songs,
            output_dir=args.output,
            fmt=args.format,
        )
        if args.report:
            from ..reports import export_report

            export_report([r.to_dict() for r in all_results], args.output, args.report)
            console.print(
                f"[green]  Verification reports saved to: {args.output.resolve()}[/green]"
            )

        missing_songs: dict[str, list[str]] = {}
        for r in all_results:
            if getattr(r, "status", "") not in ("downloaded", "verified"):
                missing_songs.setdefault(r.artist, []).append(r.song)
                # Ensure the bad file is deleted if attempting to repair
                if getattr(args, "repair", False) and getattr(r, "file_path", None):
                    try:
                        p = Path(r.file_path)
                        if p.exists():
                            p.unlink()
                    except Exception:
                        pass

        if missing_songs:
            import json as _json

            out_missing = args.output / "missing_songs.json"
            with out_missing.open("w", encoding="utf-8") as f:
                _json.dump(missing_songs, f, indent=2, ensure_ascii=False)
            console.print(f"[yellow]  Generated missing/failed songs to: {out_missing}[/yellow]")

            if getattr(args, "repair", False):
                total_missing = sum(len(lst) for lst in missing_songs.values())
                console.print(
                    f"\n[cyan]Starting repair cycle for {total_missing} "
                    f"missing/corrupted files...[/cyan]"
                )

                # Force re-download by bypassing 'skip_existing'
                repair_results = dl.download_batch(
                    songs=missing_songs,
                    output_dir=args.output,
                    fmt=args.format,
                    quality=args.quality,
                    skip_existing=False,
                    report_formats=args.report or None,
                    update_json_path=args.file if args.update_json else None,
                )
                queue_stats = record_retry_queue(args.output, repair_results or [])
                print_action_summary(
                    console,
                    repair_results or [],
                    args,
                    queue_stats,
                    load_retry_details(args.output),
                )
            else:
                try:
                    pending_songs, warning = read_retry_queue(args.output)
                except RetryQueueError as error:
                    pending_songs, warning = {}, str(error)
                verify_queue_stats: dict[str, int | str] = {
                    "pending": sum(len(items) for items in pending_songs.values()),
                    "added": 0,
                    "requeued": 0,
                    "removed": 0,
                }
                if warning:
                    verify_queue_stats["warning"] = warning
                print_action_summary(
                    console,
                    all_results,
                    args,
                    verify_queue_stats,
                    load_retry_details(args.output),
                )
        else:
            console.print("[green]  All songs verified successfully![/green]")

    elif getattr(args, "review", False):
        from .review import run_interactive_review

        run_interactive_review(
            console=console,
            dl=dl,
            songs=songs,
            output_dir=args.output,
            fmt=args.format,
            quality=args.quality,
            only_suspects=args.review_only_suspects,
            active=getattr(args, "active_review", False),
            clip_seconds=args.review_clip_seconds,
        )

    elif getattr(args, "url", None):
        console.print(f"[cyan]Downloading from URL: {args.url}[/cyan]")

        limit_val = getattr(args, "limit", None)
        url_results = dl.download_url_results(
            url=args.url,
            output_dir=args.output,
            fmt=args.format,
            quality=args.quality,
            max_downloads=limit_val,
            skip_existing=args.skip_existing,
            match_title=args.match_title,
            reject_title=args.reject_title,
        )
        queue_stats = record_retry_queue(args.output, url_results or [])
        print_action_summary(
            console,
            url_results or [],
            args,
            queue_stats,
            load_retry_details(args.output),
        )
    else:
        results = dl.download_batch(
            songs=songs,
            output_dir=args.output,
            fmt=args.format,
            quality=args.quality,
            skip_existing=args.skip_existing,
            report_formats=args.report or None,
            update_json_path=args.file if args.update_json else None,
        )
        report_unverified(console, results or [], args.output)
        queue_stats = record_retry_queue(args.output, results or [])
        print_action_summary(
            console,
            results or [],
            args,
            queue_stats,
            load_retry_details(args.output),
        )

    if not (getattr(args, "verify", False) or getattr(args, "repair", False)) and args.report:
        console.print(f"[green]  Reports saved to: {args.output.resolve()}[/green]")

    if log_fh:
        log_fh.close()


if __name__ == "__main__":
    main()
