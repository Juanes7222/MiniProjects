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
    competition = (
        snapshot.get("competition") or (entry.get("selection_trace") or {}).get("competition") or {}
    )
    reasons = []
    score = 0.0
    audit = cand.get("audit") or {}
    codes = set(audit.get("codes", []))
    reasons.extend(audit.get("reasons", []))
    if codes & {"pinned_mismatch", "changed_id", "user_rejected", "model_veto"}:
        score += 5
    if codes & {"duplicate_audio", "duplicate_media"}:
        score += 3
    if codes - {
        "unresolved",
        "audio_conflict",
        "fingerprint_conflict",
        "duplicate_media",
        "duplicate_audio",
    }:
        score += 2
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
    return score, list(dict.fromkeys(reasons))


def _channel(entry):
    return entry.get("channel_id") or (entry.get("channel_url") or "").rstrip("/").split("/")[-1]


def expected_gain(good, bad):
    """Expected reduction in Beta(1,1) posterior variance after one human answer."""
    total = good + bad + 2
    p = (good + 1) / total
    return p * (1 - p) / (total + 1) ** 2


def prioritize(candidates, rules):
    seen = Counter()
    labels = Counter()
    for key, rule in rules.items():
        artist = key.split("::", 1)[0]
        for kind in ("accept", "reject"):
            seen[artist] += len(rule.get(kind, []))
            for code in set(rule.get(kind, [])):
                channel = rule.get("feedback_channels", {}).get(code)
                if channel:
                    labels[artist, channel, kind] += 1
    volume = Counter((norm(c["artist"]), _channel(c["entry"])) for c in candidates if c["path"])
    queue = []
    for c in candidates:
        row = c["entry"]
        key = rule_key(c["artist"], c["song"])
        media = f"{platform(row)}:{media_id(row)}"
        rule = rules.get(key, {})
        reviewed = media in rule.get("accept", []) or media in rule.get("reject", [])
        score, reasons = priority(c)
        a, channel = norm(c["artist"]), _channel(row)
        gain = 0.0
        if channel and not reviewed and volume[a, channel] > 1:
            gain = 36 * expected_gain(labels[a, channel, "accept"], labels[a, channel, "reject"])
            score += gain * min(1.5, log2(volume[a, channel]))
            if gain >= 0.5:
                reasons.append("canal frecuente con pocas correcciones")
        queue.append(
            dict(c, priority=score, reasons=reasons, reviewed=reviewed, channel_gain=round(gain, 4))
        )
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
