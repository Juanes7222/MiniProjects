"""Train a portable LambdaMART reranker on groups of competing releases."""

from __future__ import annotations

import argparse
import math
from collections import defaultdict
from pathlib import Path

from tools.catalog_experiment import perturbed_duration, release_cases
from ytdl_core.config import Config
from ytdl_core.json_io import write_json_atomic
from ytdl_core.learned import FEATURES, features, tree_score
from ytdl_core.matching import norm
from ytdl_core.scorer import rank_results


def groups(cases, mode):
    artists = {}
    parts = defaultdict(list)
    for c in cases:
        split = c["split"]
        if artists.setdefault(norm(c["artist"]), split) != split:
            raise ValueError("An artist appears in more than one split")
        if c.get("expected") is None:
            continue
        duration = perturbed_duration(c, mode) if c["expected"] else None
        ranked = rank_results(c["pool"], c["artist"], c["song"], duration, Config())
        group = [
            (features(row), int(row["id"] in c["expected"]))
            for row, score, _ in ranked
            if score >= Config.SCORE_THRESHOLD_REJECT
        ]
        if {label for _, label in group} == {0, 1}:
            parts[split].append(group)
    return parts


def feedback_groups(path):
    """Only compare explicit approvals and rejections for the same request."""
    from tools.acceptance import artist_split, reviewed
    from ytdl_core.matching import load_rules

    parts = defaultdict(list)
    for key, rule in load_rules(path).items():
        group = []
        for _, snapshot, label in reviewed({key: rule}):
            fields = snapshot.get("features", {})
            if set(fields) == set(FEATURES):
                group.append(([fields[k] for k in FEATURES], label))
        if {y for _, y in group} == {0, 1}:
            parts[artist_split(key.split("::", 1)[0])].append(group)
    return parts


def compact(node):
    if "leaf_value" in node:
        return node["leaf_value"]
    if node["decision_type"] != "<=":
        raise ValueError("Only numeric splits can be exported")
    return [
        node["split_feature"],
        node["threshold"],
        compact(node["left_child"]),
        compact(node["right_child"]),
    ]


def train(parts):
    import numpy as np
    from lightgbm import LGBMRanker
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import brier_score_loss

    def arrays(split):
        groups = parts.get(split, [])
        if not groups or any({y for _, y in group} != {0, 1} for group in groups):
            raise ValueError(f"Missing positive/negative comparisons in {split}")
        x, y = zip(*(pair for group in groups for pair in group), strict=True)
        return np.asarray(x, dtype=float), np.asarray(y), [len(group) for group in groups]

    x, y, sizes = arrays("train")
    ranker = LGBMRanker(
        objective="lambdarank",
        n_estimators=50,
        max_depth=3,
        num_leaves=8,
        learning_rate=0.06,
        n_jobs=2,
        verbosity=-1,
        random_state=42,
    )
    ranker.fit(x, y, group=sizes)
    booster = ranker.booster_
    trees = [compact(t["tree_structure"]) for t in booster.dump_model()["tree_info"]]

    def scores(x):
        raw = booster.predict(x, num_threads=2)
        portable = np.array([tree_score(v, trees) for v in x])
        np.testing.assert_allclose(portable, raw, atol=1e-8, rtol=1e-8)
        return raw.reshape(-1, 1)

    cx, cy, _ = arrays("calibrate")
    cal = LogisticRegression().fit(scores(cx), cy)
    if cal.coef_[0, 0] <= 0:
        raise ValueError("Inverted calibration")
    tx, ty, _ = arrays("test")
    prob = cal.predict_proba(scores(tx))[:, 1]
    return dict(
        kind="lambdamart",
        features=list(FEATURES),
        trees=trees,
        scale=float(cal.coef_[0, 0]),
        offset=float(cal.intercept_[0]),
        comparisons={k: len(v) for k, v in parts.items()},
        test_candidates=len(ty),
        brier=float(brier_score_loss(ty, prob)),
    )


def evaluate(cases, model, mode):
    # Use the production scorer, including vetoes and deterministic tie breaking.
    cfg = Config(SELECTION_RANKER=model)
    positions = []
    for c in cases:
        if c["split"] != "test":
            continue
        ranked = rank_results(c["pool"], c["artist"], c["song"], perturbed_duration(c, mode), cfg)
        pos = next(
            (
                i
                for i, (row, score, _) in enumerate(ranked, 1)
                if score >= cfg.SCORE_THRESHOLD_REJECT and row["id"] in c["expected"]
            ),
            None,
        )
        if pos:
            positions.append(pos)
    n = len(positions)
    return dict(
        n=n,
        top1=positions.count(1),
        recall4=sum(p <= 4 for p in positions) / n,
        mrr=sum(1 / p for p in positions) / n,
        ndcg4=sum(1 / math.log2(p + 1) for p in positions if p <= 4) / n,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "--feedback",
        action="store_true",
        help="Use rules with positive and negative manual reviews of the same song",
    )
    args = parser.parse_args()
    if args.feedback:
        model = train(feedback_groups(args.directory))
        model["scope"] = "Explicitly reviewed alternatives for the same artist and title."
        write_json_atomic(args.output, model)
        print(model["comparisons"])
        return
    cases = list(release_cases(args.directory))
    model = train(groups(cases, "jitter_3"))
    model["scope"] = (
        "Release ID, artist-disjoint splits, simulated +/-3s duration errors. Experimental."
    )
    model["trials"] = {
        mode: {
            name: evaluate(cases, m, mode) for name, m in (("heuristic", {}), ("lambdamart", model))
        }
        for mode in ("exact", "jitter_3", "jitter_10", "missing")
    }
    write_json_atomic(args.output, model)
    print({k: v for k, v in model.items() if k != "trees"})


if __name__ == "__main__":
    main()
