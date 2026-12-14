"""Validate phase 10 local runs and rebuild the paired report, without network access."""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

from tools.benchmark_recordings import question_controls
from tools.phase8_manifest import encode
from tools.phase9_results import export, metrics, overlay, validated, transitions

MODELS = ("decider", "kev")


def load_gz(path):
    return gzip.decompress(path.read_bytes())


def historical(root):
    old = json.loads(load_gz(root / "fase8/candidatos.json.gz"))
    updates = {c["number"]: c for c in json.loads(load_gz(root / "fase9/ampliacion.json.gz"))}
    return [updates.get(c["number"], c) for c in old]


def previous(root):
    runs = json.loads(load_gz(root / "fase9/resultados.json.gz"))
    first = load_gz(root / "fase8/candidatos.json.gz")
    before = validated(first, runs["phase9"])
    if "patch9" in runs:
        keys = {(r["artist"], r["song"]) for r in runs["patch9"]["decider"]["results"]}
        cases = [c for c in json.loads(first) if (c["artist"], c["song"]) in keys]
        before = overlay(before, validated(encode(cases), runs["patch9"]))
    return overlay(before, validated(load_gz(root / "fase9/ampliacion.json.gz"), runs["catalog9"]))


def controls():
    return [
        dict(c, number=20001 + i, label="catalogue", scenario=c["label"])
        for i, c in enumerate(question_controls())
    ]


def retest_cases(cases, run):
    """Include both passes if either pass had a directional vote plus uncertainty."""
    results = run["results"]
    if len(results) != 2 * len(cases):
        raise ValueError("Expected a complete two-order run")
    return [
        c
        for i, c in enumerate(cases)
        if any(
            e.get("comparison")
            and set(e["comparison"]["votes"]) in ({"A", "unknown"}, {"B", "unknown"})
            for r in (results[i], results[i + len(cases)])
            for e in r["evaluations"]
        )
    ]


def read_runs(folder):
    data = {}
    for key in ("hist10", "new10", "base10", "qc10", "witt10"):
        names = (*MODELS, "heuristic") if key in ("hist10", "new10") else MODELS
        data[key] = {
            name: json.loads((folder / f"{key}-{name}.json").read_text(encoding="utf8"))
            for name in names
        }
    # Full repeats with the final code do not need the experimental tie replays.
    path = folder / "tie10-kev.json"
    if path.exists():
        data["tie10"] = {"kev": json.loads(path.read_text(encoding="utf8"))}
    return data


def evaluation(cases, before, after, destination):
    for name in MODELS:
        for c in cases:
            n = c["number"]
            if before[name][0][n]["top20"] != after[name][0][n]["top20"]:
                raise ValueError(f"Different shortlist at {n}")
    result = {
        "phase9": metrics(cases, before),
        "phase10": metrics(cases, after),
        "changes": transitions(cases, before, after),
    }
    export(destination, cases, {"F9": before, "F10": after})
    return result


def compare(folder, runs):
    root = folder.parent
    existing = historical(root)
    fresh_raw = load_gz(folder / "nuevas.json.gz")
    fresh = json.loads(fresh_raw)
    labels = json.loads((folder / "nuevas.json").read_text(encoding="utf8"))
    for c, r in zip(fresh, labels, strict=True):
        if c["expected"] != [r["id"]] or any(c[k] != r[k] for k in ("artist", "song", "number")):
            raise ValueError("New catalogue labels do not match the frozen input")
    old = previous(root)
    rerun = validated(encode(existing), runs["hist10"])
    new = validated(fresh_raw, runs["new10"])
    baseline = validated(fresh_raw, runs["base10"])
    # Ranking was held fixed, so both sides share the same deterministic control.
    baseline["heuristic"] = new["heuristic"]
    if "tie10" in runs:
        subset = retest_cases(fresh, runs["new10"]["kev"]) + retest_cases(
            existing, runs["hist10"]["kev"]
        )
        repeated = validated(encode(subset), runs["tie10"])
        rerun = overlay(rerun, repeated)
        new = overlay(new, repeated)
    summary = {
        "historical": evaluation(existing, old, rerun, folder / "historicas.csv"),
        "new": evaluation(fresh, baseline, new, folder / "comparacion.csv"),
    }
    checks = controls()
    verified = validated(encode(checks), runs["qc10"])
    witt = validated(
        (root / "fase8/control.json").read_text(encoding="utf8").encode(), runs["witt10"]
    )
    for name in MODELS:
        summary[name] = {
            "scenarios": {
                r["scenario"]: verified[name][0][r["number"]]["selected"]
                in (r["expected"] or [None])
                for r in checks
            },
            "witt": [order[386]["selected"] for order in witt[name]],
            "historical_witt": rerun[name][0][386]["selected"],
            "listing_ties": [
                r["number"]
                for group, results in ((existing, rerun), (fresh, new))
                for r in group
                if any(
                    (e.get("comparison") or {}).get("result") == "same_listing"
                    for e in results[name][0][r["number"]]["evaluations"]
                )
            ],
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--runs", type=Path, help="Import local benchmark JSON files")
    parser.add_argument(
        "--prepare", type=Path, help="Write replay inputs into this directory and exit"
    )
    args = parser.parse_args()
    if args.prepare:
        args.prepare.mkdir(exist_ok=True, parents=True)
        (args.prepare / "hist10.json").write_bytes(encode(historical(args.folder.parent)))
        (args.prepare / "controls10.json").write_bytes(encode(controls()))
        return
    path = args.folder / "resultados.json.gz"
    runs = read_runs(args.runs) if args.runs else json.loads(load_gz(path))
    summary = compare(args.folder, runs)
    if args.runs:
        path.write_bytes(gzip.compress(encode(runs), mtime=0))
    (args.folder / "metricas.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    main()
