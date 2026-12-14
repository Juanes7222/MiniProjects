"""Optional reranking and Platt calibration using portable numeric coefficients."""

from __future__ import annotations

import json
import math
from pathlib import Path

LEGACY_FEATURES = ("title", "credit", "catalog", "duration", "trust", "retrieval", "edition_risk")
FEATURES = (*LEGACY_FEATURES, "duration_proximity")


def features(entry: dict) -> list[float]:
    bd = entry.get("_heuristic_breakdown") or entry.get("_score_breakdown") or {}
    ref = entry.get("_reference_duration")
    seconds = entry.get("duration")
    return [
        entry.get("_title_similarity", 0),
        float(bool(entry.get("_artist_credit"))),
        float(bool(bd.get("catalog_match"))),
        sum(v for k, v in bd.items() if k.startswith("duration_")) / 35,
        bd.get("trusted_channel", 0) / 65,
        bd.get("query_consensus", 0) / 10,
        float(bool(entry.get("_candidate_edition_risk", entry.get("_edition_risk")))),
        1 / (1 + abs(float(seconds) - float(ref)) / 3) if ref and seconds else 0.0,
    ]


def selection_snapshot(entry: dict) -> dict | None:
    """Keep the evidence from before a human decision, independent of the eventual winner."""
    from .matching import media_id, platform

    if not media_id(entry) or "_main_title" not in entry or entry.get("_confirmed"):
        return None
    return {
        "media": f"{platform(entry)}:{media_id(entry)}",
        "features": dict(zip(FEATURES, features(entry), strict=True)),
        "competition": entry.get("_competition"),
        "provider": entry.get("_decision_provider", "heuristic"),
        "model": entry.get("_decision_model"),
        "contract": entry.get("_decision_contract"),
        "score": entry.get("_decision_score"),
    }


def load_ranker(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("Invalid ranking model")
    if data.get("kind") == "lambdamart":
        trees = data.get("trees")
        if (
            data.get("features") != list(FEATURES)
            or not isinstance(trees, list)
            or not 1 <= len(trees) <= 500
            or not math.isfinite(data["scale"])
            or data["scale"] <= 0
            or not math.isfinite(data["offset"])
        ):
            raise ValueError("Incompatible LambdaMART ranker")
        for tree in trees:
            _validate_tree(tree)
        return data
    if data.get("features") not in (list(FEATURES), list(LEGACY_FEATURES)) or len(
        data["weights"]
    ) != len(data["features"]):
        raise ValueError("Incompatible selection ranker")
    if not all(
        math.isfinite(v) for v in [*data["weights"], data["bias"], data["scale"], data["offset"]]
    ):
        raise ValueError("Invalid ranker coefficients")
    return data


def _validate_tree(node, depth=0):
    if isinstance(node, (float, int)) and math.isfinite(node):
        return
    if not (
        depth < 16
        and isinstance(node, list)
        and len(node) == 4
        and type(node[0]) is int
        and 0 <= node[0] < len(FEATURES)
        and isinstance(node[1], (float, int))
        and math.isfinite(node[1])
    ):
        raise ValueError("Invalid LambdaMART node")
    _validate_tree(node[2], depth + 1)
    _validate_tree(node[3], depth + 1)


def tree_score(values, trees):
    total = 0.0
    for node in trees:
        while isinstance(node, list):
            i, threshold, left, right = node
            node = left if values[i] <= threshold else right
        total += node
    return total


def predict(entry: dict, model: dict) -> float:
    values = features(entry)
    if model.get("kind") == "lambdamart":
        logit = tree_score(values, model["trees"])
    else:
        logit = model["bias"] + sum(
            x * w for x, w in zip(values[: len(model["weights"])], model["weights"], strict=True)
        )
    calibrated = model["scale"] * logit + model["offset"]
    return 1 / (1 + math.exp(-min(60, max(-60, calibrated))))


def load_acceptance(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf8"))
    if (
        not isinstance(data, dict)
        or data.get("scope") != "human"
        or data.get("provider") not in ("kev", "decider")
        or not data.get("model")
        or not isinstance(data.get("contract"), int)
        or not math.isfinite(data["scale"])
        or data["scale"] <= 0
        or not math.isfinite(data["offset"])
    ):
        raise ValueError("Expected a human acceptance calibration for one local model")
    return data


def acceptance(entry, calibration):
    """Never substitute a release-study result for human review probability."""
    if (
        not calibration
        or calibration.get("scope") != "human"
        or calibration["provider"] != str(entry.get("_decision_provider")).lower()
        or calibration["contract"] != entry.get("_decision_contract")
        or calibration["model"] != entry.get("_decision_model")
        or entry.get("_decision_score") is None
    ):
        return None
    value = calibration["scale"] * entry["_decision_score"] + calibration["offset"]
    return 1 / (1 + math.exp(-max(-60, min(60, value))))
