"""Offline release identification study. Uses cached album lists, never user downloads."""

from __future__ import annotations

import argparse
import json
import hashlib
from collections import defaultdict
from pathlib import Path

from tools.train_selection import samples, train
from tools.artist_index import manifests
from ytdl_core.config import Config
from ytdl_core.learned import features
from ytdl_core.matching import norm
from ytdl_core.scorer import rank_results


def release_cases(directory):
    """One query per distinct release. Only the album manifest determines labels."""
    groups = defaultdict(dict)
    albums, conflicts = manifests(directory)
    for album, year, tracks in albums:
        for title, vid, credits, _, length, available in tracks:
            if vid in conflicts:
                continue
            if not (title and vid and length and available and credits and credits[0].get("id")):
                continue
            artist = credits[0]["name"]
            key = norm(artist), norm(title)
            groups[key][vid, norm(album)] = {
                "id": vid,
                "title": title,
                "artists": [a["name"] for a in credits],
                "artist_ids": [a.get("id") for a in credits],
                "channel": artist,
                "album": album,
                "year": year,
                "duration": int(length),
                "_source": "ytmusic_album",
            }
    for (artist, _), releases in groups.items():
        if len({album for _, album in releases}) < 2:
            continue
        split = int(hashlib.sha256(artist.encode()).hexdigest(), 16) % 10
        # A video appearing on several releases is not a reliable negative.
        pool = [
            row
            for (vid, album), row in releases.items()
            if not any(v == vid and a != album for v, a in releases)
        ]
        if len({norm(row["album"]) for row in pool}) < 2:
            continue
        for row in pool:
            positives = [r["id"] for r in pool if norm(r["album"]) == norm(row["album"])]
            if len(positives) != 1:
                continue
            yield dict(
                artist=row["artists"][0],
                song=row["title"],
                expected=positives,
                reference_album=row["album"],
                reference_duration=row["duration"],
                pool=pool,
                split="train" if split < 6 else "calibrate" if split < 8 else "test",
            )


def compare(cases):
    from lightgbm import LGBMClassifier
    from xgboost import XGBClassifier
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss

    parts = samples(cases)
    x, y = zip(*parts["train"], strict=True)
    cx, cy = zip(*parts["calibrate"], strict=True)
    tx, ty = zip(*parts["test"], strict=True)
    queries = []
    for case in cases:
        if case["split"] != "test":
            continue
        ranked = rank_results(
            case["pool"], case["artist"], case["song"], case["reference_duration"], Config()
        )
        rows = [r for r, s, _ in ranked if s >= Config.SCORE_THRESHOLD_REJECT]
        if rows and any(r["id"] in case["expected"] for r in rows):
            queries.append((rows, case["expected"]))
    report = {
        "requests": {s: sum(c["split"] == s for c in cases) for s in parts},
        "artists": {s: len({norm(c["artist"]) for c in cases if c["split"] == s}) for s in parts},
        "evaluated_test_requests": len(queries),
        "heuristic_top1": sum(rows[0]["id"] in ids for rows, ids in queries) / len(queries),
    }
    for name, estimator in (
        ("logistic", LogisticRegression(max_iter=1000)),
        (
            "lightgbm",
            LGBMClassifier(n_estimators=50, num_leaves=8, n_jobs=2, verbosity=-1, random_state=42),
        ),
        ("xgboost", XGBClassifier(n_estimators=50, max_depth=3, n_jobs=2, random_state=42)),
    ):
        estimator.fit(np.asarray(x), np.asarray(y))

        def logits(data):
            data = np.asarray(data)
            if name == "lightgbm":
                return estimator.booster_.predict(data, raw_score=True, num_threads=2)
            if name == "xgboost":
                return estimator.predict(data, output_margin=True)
            return estimator.decision_function(data)

        cal = LogisticRegression().fit(logits(cx).reshape(-1, 1), cy)
        scores = cal.predict_proba(logits(tx).reshape(-1, 1))[:, 1]
        all_rows = [r for rows, _ in queries for r in rows]
        prob = cal.predict_proba(logits([features(r) for r in all_rows]).reshape(-1, 1))[:, 1]
        offset, correct = 0, 0
        for rows, ids in queries:
            winner = max(
                enumerate(rows),
                key=lambda item: item[1]["_composite_score"] + round(40 * prob[offset + item[0]]),
            )[1]
            correct += winner["id"] in ids
            offset += len(rows)
        report[name] = {
            "brier": float(brier_score_loss(ty, scores)),
            "top1": correct / len(queries),
        }
    return report


def duration_trial(cases, model):
    """Hold the learned coefficients fixed while changing only the reference clock."""
    from ytdl_core.learned import predict

    report = {}
    for mode in ("exact", "jitter_3", "jitter_10", "missing"):
        totals = {"n": 0, "heuristic": 0, "logistic": 0}
        for case in cases:
            if case["split"] != "test":
                continue
            ref = perturbed_duration(case, mode)
            ranked = rank_results(case["pool"], case["artist"], case["song"], ref, Config())
            rows = [r for r, score, _ in ranked if score >= Config.SCORE_THRESHOLD_REJECT]
            if not any(r["id"] in case["expected"] for r in rows):
                continue
            winner = max(rows, key=lambda r: r["_composite_score"] + round(40 * predict(r, model)))
            totals["n"] += 1
            totals["heuristic"] += int(rows[0]["id"] in case["expected"])
            totals["logistic"] += int(winner["id"] in case["expected"])
        report[mode] = totals
    return report


def perturbed_duration(case, mode):
    if mode == "missing":
        return None
    width = {"exact": 0, "jitter_3": 3, "jitter_10": 10}[mode]
    seed = hashlib.sha256(case["expected"][0].encode()).digest()
    return case["reference_duration"] + int.from_bytes(seed, "big") % (2 * width + 1) - width


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("directory", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument(
        "--jitter",
        action="store_true",
        help="Perturb reference seconds deterministically by up to three seconds",
    )
    args = p.parse_args()
    cases = list(release_cases(args.directory))
    originals = cases
    if args.jitter:
        cases = [dict(c, reference_duration=perturbed_duration(c, "jitter_3")) for c in cases]
    model = train(cases)
    model["scope"] = (
        "Experimental release metadata only. Reference duration supplied. No voice labels."
    )
    model["comparison"] = compare(cases)
    if args.jitter:
        model["duration_trials"] = duration_trial(originals, model)
        model["scope"] += " Training, calibration and comparison with simulated +/-3 s offsets."
    args.output.write_text(json.dumps(model, indent=2), encoding="utf8")
    print(json.dumps(model["comparison"], indent=2))


if __name__ == "__main__":
    main()
