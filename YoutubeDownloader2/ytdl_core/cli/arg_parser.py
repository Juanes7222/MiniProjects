"""
Argument parser for ytdl_core CLI.

All argparse definitions live here. The ``parse_args()`` function returns
a fully-validated ``argparse.Namespace``.
"""

from __future__ import annotations

import argparse
import math
import re
import sys
from pathlib import Path

from ..config import Config
from ..decider_server import (
    DEFAULT_GRAPH_B_BUCKETS as _DECIDER_DEFAULT_GRAPH_B_BUCKETS,
    DEFAULT_GRAPH_T_BUCKETS as _DECIDER_DEFAULT_GRAPH_T_BUCKETS,
)
from ..decider_server import DEFAULT_PACKAGE as _DECIDER_DEFAULT_PACKAGE
from ..profiles import ProfileError, load_profile
from .commands import MODES, PROVIDERS, SOURCES, expand, overview, validate_command

_CONFIG = Config()

# One flag per decision model, and the same three rules for all of them. Written
# as a table rather than six repeated blocks because the rules are not per-model:
# a decision model re-runs the search it is deciding between, so it cannot share
# a run with a single URL, with the post-download verifiers, or with a dry run.
_DECISION_PROVIDERS: tuple[tuple[str, str], ...] = (
    ("jev", "--jev"),
    ("kev", "--kev"),
    ("decider", "--decider"),
)


def _reject_provider_conflicts(parser: argparse.ArgumentParser, args: argparse.Namespace) -> None:
    for attribute, flag in _DECISION_PROVIDERS:
        if not getattr(args, attribute, False):
            continue
        if args.url:
            parser.error(f"{flag} cannot be used with --url")
        if args.verify or args.repair or args.review:
            parser.error(f"{flag} cannot be combined with --verify, --repair, or --review")
        if args.dry_run:
            parser.error(f"{flag} cannot be used with --dry-run")


# Former flag -> what to type instead. The old spellings are still accepted as
# argparse aliases on the same dest, so an existing command line keeps working;
# this only says so once, on stderr, rather than letting it rot unnoticed.
_DEPRECATED_FLAGS: dict[str, str] = {
    "--jev-runs": "--decision-runs",
    "--kev-runs": "--decision-runs",
    "--jev-threshold": "--decision-threshold",
    "--kev-threshold": "--decision-threshold",
    "--kev-timeout": "--decision-timeout",
}


def _warn_deprecated_flags(argv: list[str] | None) -> None:
    tokens = list(argv) if argv is not None else sys.argv[1:]
    used = {
        replacement
        for token in tokens
        if (replacement := _DEPRECATED_FLAGS.get(token.split("=", 1)[0])) is not None
    }
    for replacement in sorted(used):
        old = [flag for flag, new in _DEPRECATED_FLAGS.items() if new == replacement]
        print(
            f"warning: {', '.join(sorted(old))} {'are' if len(old) > 1 else 'is'} "
            f"deprecated; use {replacement}",
            file=sys.stderr,
        )


def _explicit_source_options(argv: list[str] | None) -> set[str]:
    option_map = {"--" + key.replace("_", "-"): key for key in SOURCES}
    tokens = list(argv) if argv is not None else sys.argv[1:]
    return {
        option_map[token.split("=", 1)[0]]
        for token in tokens
        if token.split("=", 1)[0] in option_map
    }


def _validate_profile_choices(
    parser: argparse.ArgumentParser,
    settings: dict[str, object],
    profile_name: str,
) -> None:
    actions = {action.dest: action for action in parser._actions}
    for key, value in settings.items():
        action = actions.get(key)
        if action is None or not action.choices:
            continue
        values = value if isinstance(value, list) else [value]
        invalid = [item for item in values if item not in action.choices]
        if invalid:
            parser.error(
                f"Invalid value for '{key}' in profile '{profile_name}': "
                f"{invalid[0]!r}. Expected one of {', '.join(map(str, action.choices))}"
            )


def build_parser() -> argparse.ArgumentParser:
    from .. import __version__

    p = argparse.ArgumentParser(
        prog="ytdl",
        usage="ytdl [comando] [opciones]",
        description=overview(),
        formatter_class=argparse.RawDescriptionHelpFormatter,
        allow_abbrev=False,
    )
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ui = p.add_argument_group("Interfaz y sesión")
    inputs = p.add_argument_group("Lista, URL o consulta local")
    operations = p.add_argument_group("Operación y revisión")
    output = p.add_argument_group("Archivos, formato e informes")
    parallel = p.add_argument_group("Workers, red y caché")
    search = p.add_argument_group("Búsqueda, filtros y selección")
    audio = p.add_argument_group("Audio, idioma y verificación")
    models = p.add_argument_group("Modelo de decisión")
    kev = p.add_argument_group("Kev local")
    decider = p.add_argument_group("Decider local")

    src = inputs.add_mutually_exclusive_group()
    src.add_argument("--resume", action="store_true", help="Reanudar el último lote del panel")
    src.add_argument(
        "--file", metavar="PATH", type=Path, help="Archivo JSON con canciones por artista"
    )
    src.add_argument(
        "--compare-audio",
        metavar=("FILE", "REFERENCE"),
        type=Path,
        nargs=2,
        help="Compare two local audio files with Chromaprint",
    )
    src.add_argument(
        "--performance",
        action="store_true",
        help="Show recent batch timings and reviewed precision",
    )
    parallel.add_argument(
        "--fixed-workers", action="store_true", help="Keep the configured concurrency fixed"
    )
    parallel.add_argument(
        "--no-performance-history", action="store_true", help="Do not store batch metrics"
    )
    src.add_argument(
        "--audit-library",
        action="store_true",
        help="Write a local selection_audit.json for the existing download state",
    )
    src.add_argument("--data", metavar="JSON_STR", help="Lista JSON escrita en el comando")
    src.add_argument(
        "--url",
        metavar="URL",
        type=str,
        help="Download a playlist, channel, or video directly by URL",
    )
    src.add_argument(
        "--retry",
        action="store_true",
        help="Retry songs saved in the output directory retry queue",
    )

    ui.add_argument(
        "--profile",
        metavar="NAME",
        help="Apply a profile from profiles.toml",
    )
    ui.add_argument(
        "--profiles-file",
        metavar="PATH",
        type=Path,
        help="Path to profiles.toml",
    )

    output.add_argument(
        "--output",
        metavar="DIR",
        type=Path,
        default=Path(_CONFIG.DEFAULT_OUTPUT_DIR),
        help="Carpeta de la biblioteca",
    )
    output.add_argument(
        "--format",
        metavar="FORMAT",
        choices=_CONFIG.SUPPORTED_FORMATS,
        default=_CONFIG.DEFAULT_FORMAT,
    )
    output.add_argument(
        "--quality",
        metavar="QUALITY",
        default=_CONFIG.DEFAULT_QUALITY,
        help="Audio bitrate (128, 192, 320) or video height (360, 480, 720, 1080, etc.)",
    )
    search.add_argument(
        "--limit",
        metavar="INT",
        type=int,
        help="Limit number of downloads from a URL (e.g. for playlists)",
    )
    search.add_argument(
        "--max-results", metavar="INT", type=int, default=_CONFIG.DEFAULT_MAX_RESULTS
    )
    search.add_argument(
        "--max-duration",
        metavar="INT",
        type=int,
        default=None,
        help=(
            f"Max length in seconds (default: {_CONFIG.MAX_DURATION_SECONDS}, "
            "0 disables it). With --url on a single video the default is not "
            "applied unless this flag is given explicitly."
        ),
    )
    search.add_argument(
        "--min-duration",
        metavar="INT",
        type=int,
        default=None,
        help=(
            f"Min length in seconds (default: {_CONFIG.MIN_DURATION_SECONDS}, "
            "0 disables it). With --url on a single video the default is not "
            "applied unless this flag is given explicitly."
        ),
    )
    search.add_argument(
        "--fuzzy-threshold",
        metavar="INT",
        type=int,
        default=_CONFIG.DEFAULT_FUZZY_THRESHOLD,
        help=argparse.SUPPRESS,
    )
    parallel.add_argument(
        "--workers",
        metavar="INT",
        type=int,
        default=_CONFIG.DEFAULT_WORKERS,
        help="Concurrencia base (por defecto %(default)s)",
    )
    parallel.add_argument(
        "--delay",
        metavar="FLOAT",
        type=float,
        nargs=2,
        default=[_CONFIG.DEFAULT_DELAY_MIN, _CONFIG.DEFAULT_DELAY_MAX],
        help=(
            "Optional extra pause before each song, in seconds. Off by default: "
            "requests are already paced per service, and only when a budget is "
            "actually exhausted."
        ),
    )
    models.add_argument(
        "--decision-timeout",
        "--kev-timeout",
        dest="decision_timeout",
        metavar="SECONDS",
        type=int,
        default=_CONFIG.DECISION_TIMEOUT_SECONDS,
        help=(
            "Per-evaluation timeout for the decision model. Raise it when the "
            "server is healthy but slow. A timeout is never retried: a slow answer "
            "needs more time, not another attempt. --kev-timeout is the former name "
            "and still works."
        ),
    )
    audio.add_argument(
        "--language-model",
        type=Path,
        help="Local faster-whisper model directory for explicit language preferences",
    )
    audio.add_argument(
        "--compare-finalists",
        action="store_true",
        help="Compare two temporary YouTube clips with local Chromaprint on a close model decision",
    )
    audio.add_argument(
        "--audio-models",
        type=Path,
        help="Local HDemucs and Whisper directory for pre-download checks",
    )
    audio.add_argument("--audio-python", type=Path, help="Isolated interpreter for --audio-models")
    audio.add_argument(
        "--audio-language",
        help="Default required vocal language, e.g. es (per-song rules take precedence)",
    )
    search.add_argument(
        "--selection-ranker", type=Path, help="Calibrated logistic or LambdaMART ranking model"
    )
    search.add_argument(
        "--acceptance-calibration",
        type=Path,
        help="Report human acceptance estimates for the matching local model",
    )
    index_options = search.add_mutually_exclusive_group()
    index_options.add_argument(
        "--artist-index",
        type=Path,
        default=Path("artist-index.local.json")
        if Path("artist-index.local.json").is_file()
        else None,
        help="Local album index for retrieval and title weights (default: artist-index.local.json when present)",
    )
    index_options.add_argument(
        "--no-artist-index",
        action="store_const",
        const=None,
        dest="artist_index",
        help="Ignore the local album index",
    )
    references = search.add_mutually_exclusive_group()
    audit = Path("auditoria_song/auditoria.csv")
    references.add_argument(
        "--catalogue-references",
        type=Path,
        default=audit if audit.is_file() else None,
        help="Use corroborated catalogue entries from an audit CSV to break ties",
    )
    references.add_argument(
        "--no-catalogue-references",
        dest="catalogue_references",
        action="store_const",
        const=None,
        help="Ignore earlier catalogue audits",
    )
    search.add_argument(
        "--deep-search",
        action="store_true",
        help="Browse up to 40 YouTube Music releases per artist for unresolved songs",
    )
    search.add_argument(
        "--selection-rules",
        type=Path,
        default=Path("selection-rules.json") if Path("selection-rules.json").is_file() else None,
        help="JSON file of release preferences and recording feedback",
    )
    models.add_argument(
        "--decision-questions",
        metavar="INT",
        type=int,
        default=_CONFIG.DECISION_MAX_QUESTIONS,
        help=(
            "Question budget per evaluation. Cost scales with questions, so this is "
            "the knob that actually bounds decision latency."
        ),
    )
    models.add_argument(
        "--decision-in-flight",
        metavar="INT",
        type=int,
        default=_CONFIG.DECISION_MAX_IN_FLIGHT,
        help=(
            "How many decision evaluations may be in flight at once. kev.serve "
            "batches up to 64 queued requests into one model pass, so several at "
            "once finish in roughly one pass instead of N; 1 makes the model "
            "strictly serial at the cost of throughput. Bounded by VRAM as much as "
            "by speed (default: %(default)s)."
        ),
    )
    parallel.add_argument(
        "--no-pipeline",
        action="store_true",
        help=(
            "Run each song end-to-end in one worker instead of staging search, "
            "verification, download and tagging separately."
        ),
    )
    parallel.add_argument(
        "--stage-workers",
        metavar="INT",
        nargs="+",
        type=int,
        help=(
            "Per-stage thread counts, in pipeline order: search verify download "
            "post. Auto-sized by default (e.g. --stage-workers 12 8 12 6)."
        ),
        dest="stage_workers",
    )
    parallel.add_argument(
        "--no-cache",
        action="store_true",
        help="Ignore and do not write the on-disk candidate/metadata/cover caches.",
    )
    parallel.add_argument(
        "--fingerprint-concurrency",
        metavar="INT",
        type=int,
        default=_CONFIG.FP_CONCURRENCY,
        help="How many 90-second partial downloads may be fingerprinted at once.",
    )
    search.add_argument(
        "--sources",
        metavar="LIST",
        default=",".join(_CONFIG.DEFAULT_SOURCES),
        help="youtube,soundcloud,bandcamp,ytmusic_api (por defecto %(default)s)",
    )
    parallel.add_argument(
        "--use-aria2c",
        action="store_true",
        help=(
            "Hand transfers to aria2c when the binary is available. Measured on a "
            "~450 KB/s link it was 75%% SLOWER than yt-dlp's own downloader (22.3s "
            "vs 12.7s for the same file), because splitting one connection's worth "
            "of bandwidth costs more in connection setup than it recovers. Only "
            "worth trying where a single connection is throttled or latency is high."
        ),
    )
    parallel.add_argument(
        "--fragment-concurrency",
        metavar="INT",
        type=int,
        default=_CONFIG.FRAGMENT_CONCURRENCY,
        help=(
            "How many DASH fragments to fetch at once per file (default: "
            "%(default)s). Note this is currently inert: the configured YouTube "
            "player clients offer audio as a single progressive HTTPS file, so "
            "there are no fragments. It applies if formats arrive segmented."
        ),
    )
    parallel.add_argument(
        "--cookies-browser",
        metavar="BROWSER",
        choices=["chrome", "firefox", "edge", "safari"],
    )
    parallel.add_argument("--cookies", metavar="FILE", type=Path, help="Path to a cookies.txt file")
    parallel.add_argument("--proxy", metavar="URL")
    search.add_argument(
        "--musicbrainz",
        action="store_true",
        help="Enrich tags from MusicBrainz and use it as the duration reference.",
    )
    search.add_argument(
        "--no-channel-search",
        action="store_true",
        help="Do not search inside channels that previously delivered this artist.",
    )
    search.add_argument(
        "--backfill-channels",
        action="store_true",
        help="Resolve and store the publishing channel of past downloads so the "
        "learned channel trust model is active on this run.",
    )

    audio.add_argument("--acoustid-key", metavar="KEY", dest="acoustid_key")
    audio.add_argument("--skip-fingerprint", action="store_true")
    audio.add_argument("--force-fingerprint", action="store_true")
    audio.add_argument(
        "--fingerprint-mode",
        choices=["lenient", "strict"],
        default="lenient",
        help="lenient: download everything, attempt AcoustID on all songs and "
        "report which ones could not be confirmed (default). "
        "strict: only download a song when AcoustID confirms it; "
        "unconfirmed songs are marked failed.",
    )
    search.add_argument(
        "--score-threshold",
        metavar="INT",
        type=int,
        default=_CONFIG.SCORE_THRESHOLD_REJECT,
        help="Mínimo de puntuación compuesta (por defecto %(default)s)",
    )
    decision = models.add_mutually_exclusive_group()
    decision.add_argument(
        "--jev",
        action="store_true",
        help="Use Jev through Vercel AI Gateway to choose the candidate for each song.",
    )
    decision.add_argument(
        "--kev",
        action="store_true",
        help="Use a local Kev server to choose the candidate for each song.",
    )
    decision.add_argument(
        "--decider",
        action="store_true",
        help=(
            "Use a local Decider server to choose the candidate for each song. Speaks "
            "the same System One API as Kev, and unlike Kev it also runs on Apple "
            "Silicon and CPU."
        ),
    )
    kev.add_argument(
        "--kev-url",
        metavar="URL",
        default="http://127.0.0.1:8009",
        help="Kev server URL (default: %(default)s).",
    )
    kev.add_argument(
        "--kev-model",
        metavar="MODEL",
        default="kev-latest",
        help="Kev API model name; the server's --run option selects the checkpoint (default: %(default)s).",
    )
    kev.add_argument(
        "--kev-run",
        metavar="CHECKPOINT",
        default="jaredpalmer/kev-4b@v1.0",
        help=(
            "Checkpoint to download and serve. Pinned to @v1.0 so the weights are "
            "reproducible; an unpinned name tracks the branch (default: %(default)s)."
        ),
    )
    kev.add_argument(
        "--kev-dir",
        metavar="PATH",
        type=Path,
        default=Path.home() / ".cache" / "ytdl" / "kev",
        help="Kev repository directory (default: %(default)s).",
    )
    kev.add_argument(
        "--kev-port",
        metavar="INT",
        type=int,
        default=8009,
        help="Local Kev server port (default: %(default)s).",
    )
    kev.add_argument(
        "--kev-startup-timeout",
        metavar="INT",
        type=int,
        default=900,
        help="Seconds to wait for Kev startup (default: %(default)s).",
    )
    kev.add_argument(
        "--kev-low-memory",
        action="store_true",
        help="Disable CUDA graphs and prefix caching on a newly launched Kev server",
    )
    kev.add_argument(
        "--kev-skip-update",
        action="store_true",
        help="Do not pull the latest Kev repository changes.",
    )
    decider.add_argument(
        "--decider-url",
        metavar="URL",
        default="http://127.0.0.1:8010",
        help="Decider server URL (default: %(default)s).",
    )
    decider.add_argument(
        "--decider-model",
        metavar="MODEL",
        default=None,
        help=(
            "Checkpoint name to send in the request body. Left unset, the name is read "
            "from the running server, which is the reliable option: decider.serve names "
            "the checkpoint after the version in its own config."
        ),
    )
    decider.add_argument(
        "--decider-run",
        metavar="CHECKPOINT",
        default="Mapika/decider-4b@v2",
        help=(
            "Checkpoint to download and serve, as repo_id or repo_id@revision. Pinned "
            "to a tag so the weights are reproducible; an unpinned name tracks the "
            "branch. Note the tag is @v2, not @v2.1: the model card's weights version "
            "and the Hub tag are different numbers, and only the tag resolves "
            "(default: %(default)s). Smaller: Mapika/decider-2b. Largest and best on "
            "a big GPU: Mapika/decider-12b."
        ),
    )
    decider.add_argument(
        "--decider-dir",
        metavar="PATH",
        type=Path,
        default=Path.home() / ".cache" / "ytdl" / "decider",
        help="Decider virtual environment directory (default: %(default)s).",
    )
    decider.add_argument(
        "--decider-port",
        metavar="INT",
        type=int,
        default=8010,
        help="Local Decider server port (default: %(default)s).",
    )
    decider.add_argument(
        "--decider-startup-timeout",
        metavar="INT",
        type=int,
        default=900,
        help="Seconds to wait for Decider startup (default: %(default)s).",
    )
    decider.add_argument(
        "--decider-package",
        metavar="SPEC",
        default=_DECIDER_DEFAULT_PACKAGE,
        help=(
            "Python package providing decider.serve, pinned for reproducibility "
            "(default: %(default)s)."
        ),
    )
    decider.add_argument(
        "--decider-skip-install",
        action="store_true",
        help="Do not create or update the Decider virtual environment.",
    )
    decider.add_argument(
        "--decider-device",
        metavar="DEVICE",
        default=None,
        help=(
            "Device for decider.serve: cuda, cuda:1, mps, cpu. Unset lets it choose "
            "(CUDA, else MPS, else CPU), which is what you want unless you know why "
            "not."
        ),
    )
    decider.add_argument(
        "--decider-graphs-t",
        metavar="LIST",
        default=_DECIDER_DEFAULT_GRAPH_T_BUCKETS,
        help=(
            "Length buckets for decider.serve's CUDA-graph grid (DECIDER_T_BUCKETS, "
            "comma-separated ints, empty string leaves decider.serve's default). The "
            "default narrows the grid from 89 captured graphs / ~25 GB VRAM on a "
            "4B checkpoint to 5 graphs / seconds of start-up; our client is strictly "
            "serial (one request in flight, short states), so larger batch and "
            "length cells would only sit unused on the GPU."
        ),
    )
    decider.add_argument(
        "--decider-graphs-b",
        metavar="LIST",
        default=_DECIDER_DEFAULT_GRAPH_B_BUCKETS,
        help=(
            "Batch buckets for decider.serve's CUDA-graph grid "
            "(DECIDER_B_BUCKETS, comma-separated ints, empty string leaves decider.serve "
            "default 1,2,4,8,16,32). Decider's default is 1 because our client is "
            "serial; raise --decision-in-flight first, and only then touch this."
        ),
    )
    fused_group = decider.add_mutually_exclusive_group()
    fused_group.add_argument(
        "--decider-kernels",
        dest="decider_kernels",
        action="store_const",
        const=True,
        default=None,
        help="Insist on the GDN Triton kernels without probing.",
    )
    fused_group.add_argument(
        "--no-decider-kernels",
        dest="decider_kernels",
        action="store_const",
        const=False,
        help="Decline the GDN Triton kernels; PyTorch's reference path is used instead.",
    )
    fused = kev.add_mutually_exclusive_group()
    fused.add_argument(
        "--kev-fused",
        dest="kev_fused",
        action="store_const",
        const=True,
        default=None,
        help=(
            "Insist on Kev's fused Qwen3.5 kernels without probing. They are worth "
            "about a third of the GPU time per batch, but some Triton/platform "
            "combinations import cleanly and then never return, so the default is to "
            "prove they answer first."
        ),
    )
    fused.add_argument(
        "--no-kev-fused",
        dest="kev_fused",
        action="store_const",
        const=False,
        help="Decline Kev's fused Qwen3.5 kernels without probing.",
    )
    models.add_argument(
        "--decision-threshold",
        "--jev-threshold",
        "--kev-threshold",
        dest="decision_threshold",
        metavar="FLOAT",
        type=float,
        default=_CONFIG.DECISION_DEFAULT_THRESHOLD,
        help=(
            "Minimum average probability required to download, for whichever decision "
            "model is in use (default: %(default)s). --jev-threshold and --kev-threshold "
            "are the former names and still work."
        ),
    )
    models.add_argument(
        "--decision-calibration-log",
        dest="decision_calibration_log",
        metavar="PATH",
        type=str,
        default=_CONFIG.DECISION_CALIBRATION_LOG,
        help=(
            "Append linked selection, outcome and review events as JSONL with each gate "
            "score and what was selected. Use it to retune the gate floors against "
            "real data instead of against a sample; empty (the default) writes nothing."
        ),
    )
    models.add_argument(
        "--decision-runs",
        "--jev-runs",
        "--kev-runs",
        dest="decision_runs",
        metavar="INT",
        type=int,
        default=_CONFIG.DECISION_DEFAULT_RUNS,
        help=(
            "Evaluations per song (default: %(default)s). Above 1 this measures how "
            "steady the model is rather than asking it again for a different answer: "
            "these models are prefilled deterministically, so the extra passes "
            "essentially repeat the same forward pass and the verdict does not change. "
            "What it does buy is the spread across runs, which is what marks a "
            "candidate unstable enough to review. Raise --decision-questions or lower "
            "--decision-timeout before you raise this. --jev-runs and --kev-runs are "
            "the former names and still work."
        ),
    )
    audio.add_argument("--no-silence-check", action="store_true")

    output.add_argument(
        "--skip-existing", action="store_true", help="Omitir archivos ya descargados"
    )
    output.add_argument(
        "--update-json",
        action="store_true",
        help="Reemplazar la lista de entrada con estados por canción",
    )
    output.add_argument(
        "--report",
        metavar="FORMAT",
        action="append",
        choices=["json", "csv", "m3u"],
        default=[],
        dest="report",
    )
    operations.add_argument("--dry-run", action="store_true", help="Buscar sin descargar")
    interface = ui.add_mutually_exclusive_group()
    interface.add_argument(
        "--tui",
        action="store_true",
        default=None,
        help="Exigir el panel interactivo (automático en terminales)",
    )
    interface.add_argument(
        "--cli",
        "--no-tui",
        dest="tui",
        action="store_false",
        default=None,
        help="Salida lineal sin abrir el panel",
    )
    ui.add_argument(
        "--quiet", action="store_true", help="Suppress regular terminal output for automation"
    )
    operations.add_argument(
        "--interactive", action="store_true", help="Confirmar cada selección en modo lineal"
    )
    operations.add_argument(
        "--select",
        action="store_true",
        help="Interactive candidate selection: browse all results and pick which to download",
    )
    operations.add_argument(
        "--preview",
        action="store_true",
        help="Enable audio preview in --select mode (requires ffplay)",
    )
    operations.add_argument(
        "--video-preview",
        action="store_true",
        help="Enable video preview in --select mode (requires ffplay)",
    )
    operations.add_argument(
        "--preview-seconds",
        metavar="INT",
        type=int,
        default=15,
        help="Preview duration in seconds (default: 15)",
    )
    output.add_argument("--log-file", metavar="FILE", type=Path)
    search.add_argument(
        "--match-title",
        metavar="REGEX",
        type=str,
        help="Include only videos matching this regex in the title",
    )
    search.add_argument(
        "--reject-title",
        metavar="REGEX",
        type=str,
        help="Exclude videos matching this regex in the title",
    )

    mode = operations.add_mutually_exclusive_group()
    mode.add_argument(
        "--verify",
        action="store_true",
        help="Verify the local library instead of downloading.",
    )
    mode.add_argument(
        "--repair",
        action="store_true",
        help="Verify the local library and automatically re-download missing or corrupted files.",
    )
    mode.add_argument(
        "--review",
        action="store_true",
        help="Interactively review fingerprint-unverified files: accept, delete, "
        "re-download, re-run fingerprint, or listen before deciding.",
    )

    operations.add_argument(
        "--review-scope", choices=("partial", "full"),
        help="TUI manual review: alerts and failures (partial) or all requests (full)",
    )
    operations.add_argument(
        "--active-review",
        action="store_true",
        help="Prioritize uncertain and diverse recordings in --review",
    )
    operations.add_argument(
        "--review-only-suspects",
        action="store_true",
        help="In --review, only show files AcoustID matched to a different song "
        "(suspected wrong downloads).",
    )

    operations.add_argument(
        "--review-clip-seconds",
        metavar="INT",
        type=int,
        default=12,
        help="Length in seconds of the listening clip used by --review (default: 12)",
    )

    return p


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = build_parser()
    argv, command = expand(argv, p)
    known, _ = p.parse_known_args(argv)
    if known.profiles_file and not known.profile:
        p.error("--profiles-file requires --profile")

    settings: dict[str, object] = {}
    profiles_path = None
    if known.profile:
        allowed_keys = {
            action.dest
            for action in p._actions
            if action.dest not in {"help", "version", "profile", "profiles_file"}
        }
        try:
            profiles_path, settings = load_profile(
                known.profile,
                known.profiles_file,
                allowed_keys,
            )
        except ProfileError as error:
            p.error(str(error))

        if _explicit_source_options(argv):
            for option in SOURCES:
                settings.pop(option, None)
        for group in (PROVIDERS, MODES):
            if any(getattr(known, key) for key in group):
                for key in group:
                    settings.pop(key, None)
        if known.decider or known.jev:
            settings.pop("kev_low_memory", None)
        if (
            known.review
            or known.dry_run
            or known.audit_library
            or known.performance
            or known.compare_audio
        ):
            settings.pop("report", None)
        if known.tui is not None or known.quiet:
            settings.pop("tui", None)
        if known.tui is True:
            settings.pop("quiet", None)
        profile_sources = [option for option in SOURCES if settings.get(option)]
        if len(profile_sources) > 1:
            p.error(
                f"Profile '{known.profile}' defines multiple sources: {', '.join(profile_sources)}"
            )
        _validate_profile_choices(p, settings, known.profile)
        p.set_defaults(**settings)

    args = p.parse_args(argv)
    validate_command(p, args, command)
    if args.quiet and (args.interactive or args.select or args.review):
        p.error("--quiet cannot be combined with interactive prompts or --review")
    args.profiles_path = profiles_path
    if known.report:
        args.report = known.report

    if args.retry and (args.verify or args.repair or args.review):
        p.error("--retry cannot be combined with --verify, --repair, or --review")

    if (args.audit_library or args.performance or args.compare_audio) and (
        args.tui
        or args.verify
        or args.repair
        or args.review
        or args.dry_run
        or args.interactive
        or args.select
        or args.update_json
        or args.decider
        or args.kev
        or args.jev
    ):
        p.error("Offline reports and comparisons cannot be combined with another operation")
    sources = [getattr(args, key) for key in SOURCES]
    if sum(source is not None and source is not False for source in sources) != 1:
        p.error("Indica un comando o una fuente. Consulta ytdl --help")

    if args.url:
        if args.audio_models:
            p.error("--audio-models requires a song request, not a direct URL")
        if args.verify or args.repair or args.review:
            p.error("--verify, --repair, and --review cannot be used with --url")
        if args.update_json:
            p.error("--update-json cannot be used with --url")
        if args.dry_run:
            p.error("--dry-run cannot be used with --url")

    if args.max_duration is not None and args.max_duration < 0:
        p.error("--max-duration must be zero or greater")
    if args.min_duration is not None and args.min_duration < 0:
        p.error("--min-duration must be zero or greater")
    if args.active_review and not args.review:
        p.error("--active-review requires --review")
    if args.review_scope and not args.review:
        p.error("--review-scope requires --review")
    if args.review_scope == "full" and args.review_only_suspects:
        p.error("--review-scope full cannot be combined with --review-only-suspects")
    if (args.audio_python or args.audio_language) and not args.audio_models:
        p.error("--audio-python and --audio-language require --audio-models")
    if args.audio_language and not (
        args.audio_language.isascii()
        and args.audio_language.isalpha()
        and 2 <= len(args.audio_language) <= 3
    ):
        p.error("Expected a two or three letter --audio-language code")
    if args.review_only_suspects and not args.review:
        p.error("--review-only-suspects requires --review")
    if args.kev_low_memory and not args.kev:
        p.error("--kev-low-memory requires --kev")
    if not 1 <= args.kev_port <= 65535:
        p.error("--kev-port must be between 1 and 65535")
    if not 1 <= args.decider_port <= 65535:
        p.error("--decider-port must be between 1 and 65535")
    if args.kev_startup_timeout < 1:
        p.error("--kev-startup-timeout must be greater than 0")
    if args.decider_startup_timeout < 1:
        p.error("--decider-startup-timeout must be greater than 0")
    if not 0 < args.decision_threshold <= 1:
        p.error("--decision-threshold must be greater than 0 and at most 1")
    if not 1 <= args.decision_runs <= _CONFIG.DECISION_MAX_RUNS:
        p.error(f"--decision-runs must be between 1 and {_CONFIG.DECISION_MAX_RUNS}")
    if args.decision_questions < 4:
        p.error("--decision-questions must be at least 4")
    if args.decision_timeout < 1:
        p.error("--decision-timeout must be greater than 0")
    if args.decision_in_flight < 1:
        p.error("--decision-in-flight must be at least 1")
    _reject_provider_conflicts(p, args)
    _warn_deprecated_flags(argv)
    if "fuzzy_threshold" in settings or any(
        token.split("=", 1)[0] == "--fuzzy-threshold" for token in argv
    ):
        print(
            "Aviso · --fuzzy-threshold ya no interviene en la selección. Usa --score-threshold para fijar el mínimo de la puntuación compuesta.",
            file=sys.stderr,
        )

    validate_options(p, args)
    raw_sources = (
        args.sources.split(",")
        if isinstance(args.sources, str)
        else [str(source) for source in args.sources]
    )
    args.sources = list(
        dict.fromkeys(source.strip().lower() for source in raw_sources if source.strip())
    )
    if not args.sources or set(args.sources) - {"youtube", "soundcloud", "bandcamp", "ytmusic_api"}:
        p.error("--sources admite youtube, soundcloud, bandcamp y ytmusic_api")
    return args


def validate_options(p, args):
    for key in (
        "workers",
        "max_results",
        "preview_seconds",
        "review_clip_seconds",
        "fingerprint_concurrency",
        "fragment_concurrency",
        "limit",
    ):
        val = getattr(args, key)
        if val is not None and val < 1:
            p.error(f"--{key.replace('_', '-')} debe ser un entero positivo")
    if args.workers > _CONFIG.MAX_WORKERS:
        p.error(f"--workers admite hasta {_CONFIG.MAX_WORKERS} trabajadores")
    if args.stage_workers is not None:
        if not 1 <= len(args.stage_workers) <= 4 or not all(
            1 <= n <= _CONFIG.MAX_WORKERS for n in args.stage_workers
        ):
            p.error(
                f"--stage-workers requiere de uno a cuatro enteros entre 1 y {_CONFIG.MAX_WORKERS}"
            )
        if args.no_pipeline or args.url or args.verify or args.review or args.dry_run:
            p.error("--stage-workers requiere una descarga por etapas")
    if not all(math.isfinite(n) for n in args.delay) or not 0 <= args.delay[0] <= args.delay[1]:
        p.error("--delay requiere dos tiempos finitos y ordenados, mayores o iguales a cero")
    if args.max_duration and args.min_duration and args.min_duration > args.max_duration:
        p.error("--min-duration no puede superar --max-duration")
    if not 0 <= args.fuzzy_threshold <= 100:
        p.error("--fuzzy-threshold debe estar entre 0 y 100")
    if (
        not args.quality.isascii()
        or not args.quality.isdecimal()
        or not 1 <= int(args.quality) <= 8192
    ):
        p.error("--quality requiere una tasa o altura entre 1 y 8192")
    if args.skip_fingerprint and (args.force_fingerprint or args.fingerprint_mode == "strict"):
        p.error("--skip-fingerprint contradice la verificación forzada o estricta")
    if (args.preview or args.video_preview) and not args.select:
        p.error("--preview y --video-preview requieren --select")
    if (args.interactive or args.select) and (
        args.dry_run or args.url or args.review or args.verify
    ):
        p.error("--select y --interactive requieren una descarga de canciones")
    if args.compare_finalists and not (args.kev or args.decider):
        p.error("--compare-finalists requiere --decider o --kev")
    if (args.limit or args.match_title or args.reject_title) and not args.url:
        p.error("--limit, --match-title y --reject-title requieren una URL")
    for pattern in (args.match_title, args.reject_title):
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                p.error(f"Expresión regular incorrecta · {exc}")
    if args.url is not None and not args.url.strip():
        p.error("--url requiere una URL")
    if args.report and (
        args.dry_run or args.review or args.performance or args.audit_library or args.compare_audio
    ):
        p.error("--report requiere una descarga, verificación o reparación")
    if args.update_json and (
        args.retry or args.verify or args.dry_run or args.review or args.repair
    ):
        p.error("--update-json requiere una descarga completa de una lista")
