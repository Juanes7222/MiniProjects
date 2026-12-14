"""Read-only assessment of historical identities. Findings are never training labels."""

from __future__ import annotations

from collections import Counter, defaultdict
from pathlib import Path

from .adaptive import reason_text
from .editions import edition_conflict
from .matching import evidence, media_id, norm, platform, rule_key, title_conflict
from .utils import strip_featuring

LABELS = {
    "duplicate_media": "El mismo ID de publicación figura en varias solicitudes",
    "duplicate_audio": "Varios archivos tienen el mismo resumen de contenido",
    "changed_id": "La grabación actual difiere de la que se revisó",
    "pinned_mismatch": "La grabación no coincide con el ID fijado",
    "audio_conflict": "El análisis acústico señaló un conflicto",
    "fingerprint_conflict": "La huella sugiere otra grabación",
    "model_veto": "El modelo señaló un veto",
    "missing_file": "El archivo registrado ya no está disponible",
    "missing_identity": "Faltan el ID y el título de origen",
    "unresolved": "La decisión original solicitó revisión",
}


def audit_entries(state, rules):
    found = {}
    groups: dict[tuple, list[str]] = defaultdict(list)
    for key, entry in state.get("downloads", {}).items():
        if "::" not in key or not isinstance(entry, dict):
            continue
        if entry.get("status") not in ("downloaded", "verified") and not entry.get("file_path"):
            continue
        artist, song = key.split("::", 1)
        rule = rules.get(rule_key(artist, song), {})
        code = f"{platform(entry)}:{media_id(entry)}"
        reasons = []
        path = entry.get("file_path")
        if path and not Path(path).is_file():
            reasons.append("missing_file")
        if media_id(entry):
            groups["duplicate_media", code].append(key)
        if entry.get("md5"):
            groups["duplicate_audio", entry["md5"]].append(key)
        if entry.get("reviewed_media") and entry["reviewed_media"] != code:
            reasons.append("changed_id")
        if rule.get("youtube_id") and code != "youtube:" + rule["youtube_id"]:
            reasons.append("pinned_mismatch")
        if code in rule.get("reject", []):
            reasons.append("user_rejected")
        confirmed = (
            entry.get("human_verified")
            or code in rule.get("accept", [])
            or (rule.get("youtube_id") and code == "youtube:" + rule["youtube_id"])
        )
        if not confirmed or "changed_id" in reasons:
            if entry.get("decision_needs_review"):
                reasons.append("unresolved")
            if (entry.get("audio_evidence") or {}).get("reason"):
                reasons.append("audio_conflict")
            if (
                not entry.get("fingerprint_verified")
                and (entry.get("fingerprint_confidence") or 0) >= 0.6
            ):
                reasons.append("fingerprint_conflict")
            if entry.get("decision_failed_gates"):
                reasons.append("model_veto")
            title = entry.get("source_title") or entry.get("matched_title")
            if title:
                row = dict(entry, title=title)
                mismatch = evidence(row, artist, song, {}, rule)
                if mismatch == "unconfirmed_artist":
                    mismatch = title_conflict(row, norm(strip_featuring(song)), {}, rule)
                # Older state files omit structured credits. Missing credits alone
                # are insufficient to overturn an existing fingerprint.
                if mismatch in {
                    "alias_only",
                    "weak_title",
                    "partial_title",
                    "different_credit",
                    "guest_only",
                    "not_lead",
                    "language_conflict",
                    "different_recording",
                    "different_artist_id",
                    "different_guest",
                    "requested_version_absent",
                    "backing_album",
                }:
                    reasons.append(mismatch)
                issue = edition_conflict(row, song, rule)
                if issue and issue not in reasons:
                    reasons.append(issue)
                if (
                    rule.get("album")
                    and row.get("album")
                    and norm(rule["album"]) != norm(row["album"])
                ):
                    reasons.append("unconfirmed_album")
            elif not media_id(entry):
                reasons.append("missing_identity")
        found[key] = dict(artist=artist, song=song, codes=reasons, related=[])
    for (kind, _), keys in groups.items():
        identities = {rule_key(found[k]["artist"], found[k]["song"]) for k in keys}
        if len(identities) < 2:
            continue
        for key in keys:
            found[key]["codes"].append(kind)
            relatives = found[key]["related"]
            for peer in keys[:6]:
                if peer != key and peer not in relatives and len(relatives) < 5:
                    relatives.append(peer)
    for item in found.values():
        item["reasons"] = [LABELS.get(code, reason_text(code)) for code in item["codes"]]
    return found


def audit_report(state, rules):
    records = audit_entries(state, rules)
    flagged = [v for v in records.values() if v["codes"]]
    return dict(
        version=1,
        inspected=len(records),
        flagged=len(flagged),
        reasons=dict(Counter(c for item in flagged for c in item["codes"])),
        items=flagged,
    )
