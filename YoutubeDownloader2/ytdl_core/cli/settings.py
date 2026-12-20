"""Construct the same runtime configuration for the panel and linear output."""

from ..cache import caches
from ..config import Config


def build_config(args) -> Config:
    config = Config()
    config.ADAPT_WORKERS = not getattr(args, "fixed_workers", False)
    config.PERFORMANCE_HISTORY = not getattr(args, "no_performance_history", False)
    config.DEEP_SEARCH = getattr(args, "deep_search", False)
    try:
        if args.selection_rules and not args.compare_audio:
            from ..matching import load_rules

            config.SELECTION_RULES_PATH = str(args.selection_rules)
            config.SELECTION_RULES = load_rules(args.selection_rules)
        if args.audit_library or args.performance or args.compare_audio:
            return config
        if getattr(args, "selection_ranker", None):
            from ..learned import load_ranker

            config.SELECTION_RANKER = load_ranker(args.selection_ranker)
        config.COMPARE_FINALISTS = getattr(args, "compare_finalists", False)
        if getattr(args, "catalogue_references", None):
            from ..catalogue_choice import load_references

            config.CATALOGUE_REFERENCES = load_references(args.catalogue_references)
        if getattr(args, "artist_index", None):
            from ..discography import load_index

            config.ARTIST_INDEX = load_index(args.artist_index)
        if getattr(args, "acceptance_calibration", None):
            from ..learned import load_acceptance

            config.ACCEPTANCE_CALIBRATION = load_acceptance(args.acceptance_calibration)
        if getattr(args, "language_model", None):
            if not args.language_model.is_dir():
                raise ValueError("Expected a local faster-whisper directory")
            config.LANGUAGE_MODEL = str(args.language_model)
        if getattr(args, "audio_models", None):
            folder = args.audio_models.resolve()
            for name in (
                "hdemucs_high_trained.pt",
                "whisper-small/model.bin",
                "whisper-small/tokenizer.json",
            ):
                if not (folder / name).is_file():
                    raise ValueError(f"Missing audio model file: {name}")
            if args.audio_python and not args.audio_python.is_file():
                raise ValueError("Missing audio interpreter")
            config.AUDIO_MODELS = str(folder)
            config.AUDIO_PYTHON = str(args.audio_python.resolve()) if args.audio_python else ""
            config.AUDIO_LANGUAGE = (args.audio_language or "").lower()
    except (OSError, TypeError, ValueError, KeyError) as exc:
        raise SystemExit(f"Selection options: {exc}") from exc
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

    return config
