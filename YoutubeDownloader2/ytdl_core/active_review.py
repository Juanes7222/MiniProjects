"""Prioritize explicit supervision without turning suggestions into labels."""

from __future__ import annotations

from collections import Counter
from heapq import nlargest
from math import log2

from .matching import media_id, norm, platform, rule_key


def capture_competition(ranked):
    """Record distances only within a scoring scale, before any download replacement."""
    viable = [
        row
        for row, _, _ in ranked
        if not row.get("_review_reason")
        and row.get("_decision_approved", True)
        and row.get("_decision_evaluated", True)
        and row.get("_composite_score", 0) > 0
    ]
    for field in ("_decision_ranking_score", "_composite_score"):
        by_id = {}
        for row in viable:
            if (row.get("_decision_ranking_score") is not None) != (
                field == "_decision_ranking_score"
            ):
                continue
            key = (platform(row), media_id(row))
            if key[1] and (key not in by_id or row[field] > by_id[key][field]):
                by_id[key] = row
        if len(by_id) < 2:
            continue
        best, second = nlargest(2, by_id.values(), key=lambda r: r[field])
        for row in by_id.values():
            _record_gap(row, second if row is best else best, field)


def _record_gap(row, runner, field):
    gap = abs(row[field] - runner[field])
    row["_competition"] = {
        "runner": f"{platform(runner)}:{media_id(runner)}",
        "gap": round(gap, 5),
        "close": round(gap, 5) <= (0.05 if field == "_decision_ranking_score" else 8),
        "disagreement": field == "_decision_ranking_score"
        and runner.get("_heuristic_score", 0) > row.get("_heuristic_score", 0),
    }


def priority(cand):
    entry = cand["entry"]
    snapshot = entry.get("selection_snapshot") or {}
    competition = snapshot.get("competition") or {}
    reasons = []
    score = 0.0
    if (entry.get("fingerprint_confidence") or 0) >= 0.6 and not entry.get("fingerprint_verified"):
        score += 4
        reasons.append("conflicto de huella")
    if (entry.get("audio_evidence") or {}).get("reason"):
        score += 4
        reasons.append("conflicto de audio")
    if competition.get("disagreement"):
        score += 2
        reasons.append("desacuerdo de clasificación")
    if competition.get("close"):
        score += 2
        reasons.append("finalistas cercanos")
    if entry.get("decision_needs_review"):
        score += 1
        reasons.append("revisión pendiente")
    p = entry.get("acceptance_probability")
    if p is not None and 0 < p < 1:
        entropy = -(p * log2(p) + (1 - p) * log2(1 - p))
        score += 2 * entropy
        if entropy > 0.8:
            reasons.append("aceptación incierta")
    elif (
        p is None
        and entry.get("decision_threshold") is not None
        and entry.get("decision_probability") is not None
    ):
        # The raw decision score is not a calibrated probability.
        distance = abs(entry["decision_probability"] - entry["decision_threshold"])
        if distance < 0.10:
            score += 1 - distance * 10
            reasons.append("cerca del umbral")
    return score, reasons


def prioritize(candidates, rules):
    seen = Counter()
    for key, rule in rules.items():
        seen[key.split("::", 1)[0]] += len(rule.get("accept", [])) + len(rule.get("reject", []))
    queue = []
    for c in candidates:
        row = c["entry"]
        key = rule_key(c["artist"], c["song"])
        media = f"{platform(row)}:{media_id(row)}"
        rule = rules.get(key, {})
        reviewed = media in rule.get("accept", []) or media in rule.get("reject", [])
        score, reasons = priority(c)
        queue.append(dict(c, priority=score, reasons=reasons, reviewed=reviewed))
    queue.sort(key=lambda c: (not c["path"], c["reviewed"], -c["priority"], c["key"]))
    # Discount repeated artists while preserving urgent conflicts and all queue entries.
    turns = Counter()
    for c in queue:
        artist = norm(c["artist"])
        c["priority"] = round(
            c["priority"] + 1 / (1 + seen[artist]) - min(2, turns[artist] * 0.75), 3
        )
        if c["path"] and not c["reviewed"]:
            turns[artist] += 1
    return sorted(queue, key=lambda c: (not c["path"], c["reviewed"], -c["priority"], c["key"]))
