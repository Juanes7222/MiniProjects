"""Optional reranking and Platt calibration using portable numeric coefficients."""

from __future__ import annotations

import json
import math
from pathlib import Path

FEATURES = ("title", "credit", "catalog", "duration", "trust", "retrieval", "edition_risk")


def features(entry: dict) -> list[float]:
    bd = entry.get("_heuristic_breakdown") or entry.get("_score_breakdown") or {}
    return [
        entry.get("_title_similarity", 0),
        float(bool(entry.get("_artist_credit"))),
        float(bool(bd.get("catalog_match"))),
        sum(v for k, v in bd.items() if k.startswith("duration_")) / 35,
        bd.get("trusted_channel", 0) / 65,
        bd.get("query_consensus", 0) / 10,
        float(bool(entry.get("_edition_risk"))),
    ]


def load_ranker(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("features") != list(FEATURES) or len(data["weights"]) != len(FEATURES):
        raise ValueError("Incompatible selection ranker")
    if not all(
        math.isfinite(v) for v in [*data["weights"], data["bias"], data["scale"], data["offset"]]
    ):
        raise ValueError("Invalid ranker coefficients")
    return data


def predict(entry: dict, model: dict) -> float:
    logit = model["bias"] + sum(
        x * w for x, w in zip(features(entry), model["weights"], strict=True)
    )
    calibrated = model["scale"] * logit + model["offset"]
    return 1 / (1 + math.exp(-min(60, max(-60, calibrated))))
