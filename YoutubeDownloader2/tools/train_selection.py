"""Fit and evaluate only on explicitly labelled, artist-disjoint candidate pools."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from collections import defaultdict

from ytdl_core.config import Config
from ytdl_core.learned import features, FEATURES
from ytdl_core.matching import media_id, norm
from ytdl_core.scorer import rank_results


def samples(cases):
    partitions = defaultdict(list)
    artists = {}
    for c in cases:
        if c.get("expected") is None:
            continue
        artist = norm(c["artist"])
        split = c.get("split")
        if split not in ("train", "calibrate", "test"):
            raise ValueError("Each labelled request needs split=train, calibrate or test")
        if artists.setdefault(artist, split) != split:
            raise ValueError("An artist appears in more than one split")
        rows = rank_results(
            c["pool"], c["artist"], c["song"], c.get("reference_duration"), Config()
        )
        for row, score, _ in rows:
            if score >= Config.SCORE_THRESHOLD_REJECT:
                partitions[split].append((features(row), int(media_id(row) in c["expected"])))
    return validate_partitions(partitions)


def feedback_samples(path):
    from tools.acceptance import artist_split, reviewed
    from ytdl_core.matching import load_rules

    parts = defaultdict(list)
    for artist, snapshot, label in reviewed(load_rules(path)):
        fields = snapshot.get("features", {})
        if set(fields) == set(FEATURES):
            parts[artist_split(artist)].append(([fields[k] for k in FEATURES], label))
    return validate_partitions(parts)


def validate_partitions(partitions):
    for split in ("train", "calibrate", "test"):
        if {y for _, y in partitions[split]} != {0, 1}:
            raise ValueError(f"Missing independently labelled positives or negatives in {split}")
    return partitions


def train(cases):
    return fit_ranker(samples(cases))


def fit_ranker(partitions):
    from sklearn.linear_model import LogisticRegression
    from sklearn.calibration import calibration_curve
    from sklearn.metrics import brier_score_loss

    x, y = zip(*partitions["train"], strict=True)
    ranker = LogisticRegression(max_iter=1000).fit(x, y)
    x, y = zip(*partitions["calibrate"], strict=True)
    cal = LogisticRegression().fit(ranker.decision_function(x).reshape(-1, 1), y)
    if cal.coef_[0, 0] <= 0:
        raise ValueError("Calibration did not confirm the ranking direction")
    x, y = zip(*partitions["test"], strict=True)
    scores = cal.predict_proba(ranker.decision_function(x).reshape(-1, 1))[:, 1]
    observed, predicted = calibration_curve(y, scores, n_bins=10, strategy="uniform")
    return {
        "features": list(FEATURES),
        "weights": ranker.coef_[0].tolist(),
        "bias": float(ranker.intercept_[0]),
        "scale": float(cal.coef_[0, 0]),
        "offset": float(cal.intercept_[0]),
        "test": {
            "n": len(y),
            "brier": float(brier_score_loss(y, scores)),
            "observed": observed.tolist(),
            "predicted": predicted.tolist(),
        },
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--feedback", action="store_true", help="Read explicit reviews from the selection rules"
    )
    args = parser.parse_args()
    if args.feedback:
        model = fit_ranker(feedback_samples(args.labels))
    else:
        model = train(json.loads(args.labels.read_text(encoding="utf8")))
    args.output.write_text(json.dumps(model, indent=2), encoding="utf8")
    print(model["test"])
