"""Replay public metadata on a local System One endpoint, without downloading audio."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path

from tools.audit_selection_gaps import ARTIST, SONG, candidate, catalog_sample
from tools.replay_selection import evaluate, metrics
from ytdl_core.config import Config
from ytdl_core.decider import DeciderClassifier
from ytdl_core.kev import KevClassifier
from ytdl_core.matching import rule_key


def controls():
    releases = catalog_sample()
    song = dict(artist=ARTIST, song=SONG, previous=releases[-1])
    return [
        dict(song, label="ambiguous", pool=releases, expected=[]),
        dict(
            song,
            label="explicit",
            pool=releases,
            rule={"album": releases[0]["album"]},
            expected=[releases[0]["id"]],
        ),
        dict(song, label="instrumental", pool=releases[-1:], expected=[]),
        dict(
            song,
            label="guest",
            pool=[
                candidate(
                    "guest",
                    artists=["Otra Voz", ARTIST],
                    artist_ids=["other", "main"],
                    title=SONG + " (feat. Marcos Witt)",
                    channel="Otra Voz",
                )
            ],
            expected=[],
        ),
        dict(
            song,
            label="same_recording",
            pool=[
                dict(row, recording_id="same-master")
                for row in (releases[0], dict(releases[0], album="Reedición", id="reissued"))
            ],
            expected=[releases[0]["id"], "reissued"],
        ),
    ]


def question_controls():
    """Constructed metadata only. No assertions about actual artists or recordings."""
    artist, title = "Grupo Horizonte", "Caminos de Luz"
    row = dict(
        id="track",
        title=title,
        artists=[artist],
        artist_ids=["group"],
        channel=artist,
        duration=240,
        album="El Viaje",
        _source="ytmusic_api",
    )

    def case(label, description, *, valid=False, duration=240, **changes):
        track = dict(row, description=description, duration=duration, **changes)
        return dict(
            artist=artist,
            song=title,
            previous=row,
            pool=[track],
            reference_duration=240,
            label=label,
            expected=["track"] if valid else [],
        )

    return [
        case("lead", "Voz principal: Grupo Horizonte. Grabación de estudio.", valid=True),
        case("author_only", "Voz principal: Ana Sol. Composición: Grupo Horizonte."),
        case(
            "late_credit",
            "Gracias por escuchar nuestro canal. " * 10
            + "Lead vocals: Ana Sol. Songwriter: Grupo Horizonte.",
        ),
        case("guest_only", "Lead vocals: Ana Sol. Featured guest only: Grupo Horizonte."),
        case("live_backing", "En vivo. Pista instrumental sin voz principal."),
        case("live_remix", "Grabado en vivo. Remix oficial del concierto."),
        case("translated", "Adaptación cantada en portugués. Título original en español."),
        case(
            "alias",
            "Cantada en español. English title for international distribution only.",
            valid=True,
        ),
        case("excerpt", "Radio edit. Extracto de la grabación original.", duration=145),
        case("short_unknown", "", duration=148),
        case("remaster", "Remasterización de la misma grabación original.", valid=True),
        case(
            "complete",
            "Grabación completa. Duración aproximada de cuatro minutos.",
            duration=237,
            valid=True,
        ),
        case("credits", "Voz principal: Grupo Horizonte. Piano: Ana Sol.", valid=True),
        case("mixed", "Interpretación original bilingüe en español e inglés.", valid=True),
    ]


def tie_control():
    case = question_controls()[0]
    case.pop("label")
    case["expected"] = None
    first = case["pool"][0]
    first["year"] = "2020"
    case["pool"].append(dict(first, id="second", year="2022", duration=238))
    return case


def album_sample(directory):
    """One unambiguous album request per artist. Only catalogue IDs are used as labels."""
    from tools.catalog_experiment import release_cases
    from ytdl_core.matching import norm

    seen = set()
    for case in release_cases(directory):
        artist = norm(case["artist"])
        if artist in seen:
            continue
        seen.add(artist)
        yield dict(case, previous=case["pool"][0], rule={"album": case["reference_album"]})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("capture", type=Path, nargs="?")
    parser.add_argument("output", type=Path)
    parser.add_argument("--provider", choices=["kev", "decider", "heuristic"], default="heuristic")
    parser.add_argument("--port", type=int)
    options = parser.add_mutually_exclusive_group()
    options.add_argument("--catalog-directory", type=Path)
    options.add_argument("--tie", action="store_true", help="Replay a neutral pair of releases")
    options.add_argument(
        "--frozen", type=Path, help="Run exactly this manifest, without extra controls"
    )
    options.add_argument(
        "--questions", action="store_true", help="Use controlled evidence conflicts"
    )
    args = parser.parse_args()
    if args.frozen:
        manifest = args.frozen.read_bytes()
        if manifest.startswith(b"\x1f\x8b"):
            manifest = gzip.decompress(manifest)
        cases = json.loads(manifest)
    elif args.questions:
        cases = question_controls()
    elif args.tie:
        cases = [tie_control()]
    elif args.catalog_directory:
        cases = list(album_sample(args.catalog_directory))
    elif args.capture:
        cases = json.loads(args.capture.read_text(encoding="utf8")) + controls()
    else:
        parser.error("Provide a capture, --questions, --tie or --catalog-directory")
    if any("pool" not in c for c in cases):
        parser.error("Use a frozen capture from tools.replay_selection")
    cfg = Config()
    client = None
    if args.provider != "heuristic":
        cls = KevClassifier if args.provider == "kev" else DeciderClassifier
        port = args.port or (8009 if args.provider == "kev" else 8010)
        client = cls(
            url=f"http://127.0.0.1:{port}",
            threshold=cfg.DECISION_DEFAULT_THRESHOLD,
            max_candidates=cfg.DECISION_MAX_CANDIDATES,
            timeout_seconds=120,
            max_attempts=1,
        )
        # Reverse trials must ask the model again, including identical payloads.
        client.reuse_enabled = False
    rows = []
    try:
        for reverse in (False, True):
            for case in cases:
                if reverse and args.frozen and not case.get("rounds") and len(case["pool"]) < 2:
                    continue
                cfg.ARTIST_REPERTOIRE = case.get("repertoire", {})
                cfg.SELECTION_RULES = {rule_key(case["artist"], case["song"]): case.get("rule", {})}
                if client:
                    from unittest.mock import patch

                    # Wrap the transport to measure question counts. Forward every call.
                    with patch.object(client, "_evaluate", wraps=client._evaluate) as calls:
                        row = evaluate(case, client, cfg, reverse)
                    row["questions"] = [list(call.args[1]) for call in calls.call_args_list]
                else:
                    row = evaluate(case, client, cfg, reverse)
                row["repeat"] = bool(
                    not args.frozen or case.get("rounds") or len(case["pool"]) >= 2
                )
                row.update(
                    reverse=reverse, label=case.get("label", "capture"), split=case.get("split")
                )
                rows.append(row)
                print(
                    row["label"],
                    row["song"],
                    reverse,
                    row["selected"],
                    len(row["evaluations"]),
                    flush=True,
                )
    finally:
        if client and hasattr(client, "close"):
            client.close()
    result = {"provider": args.provider, "results": rows}
    if client:
        result["transport"] = client.telemetry()
    if args.frozen:
        result["manifest_sha256"] = hashlib.sha256(manifest).hexdigest()
    for kind in ("capture", "controls"):
        subset = [r for r in rows if (r["label"] == "capture") == (kind == "capture")]
        forward = [r for r in subset if not r["reverse"]]
        result[kind] = metrics(forward)
        result[kind]["correct"] = sum(
            r["selected"] in (r["expected"] or [None]) for r in forward if r["expected"] is not None
        )
        result[kind]["questions"] = sum(
            len(batch) for r in forward for batch in r.get("questions", [])
        )
        repeated = [r for r in forward if r["repeat"]]
        result[kind]["order_changes"] = sum(
            a["selected"] != b["selected"]
            for a, b in zip(repeated, subset[len(forward) :], strict=True)
        )
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf8")


if __name__ == "__main__":
    main()
