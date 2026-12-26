"""Present the evidence about a recording independently of its transfer status."""

from __future__ import annotations

from ..matching import media_id, platform, playlist_release_conflict, rule_key
from ..state import PRESENT_STATUSES


def prior_choice(row, pair, rules, history):
    """Match the actual recording, never a proposal, title or initial candidate."""
    identifier = media_id(row)
    if not identifier or row.get("human_verified") is False:
        return False
    key = rule_key(*pair)
    rule = rules.get(key, {})
    code = f"{platform(row)}:{identifier}"
    if (
        code in rule.get("reject", ())
        or row.get("fingerprint_label") == "recording rejected manually"
    ):
        return False
    if rule.get("youtube_id") or rule.get("_playlist_recording"):
        if playlist_release_conflict(row, rule):
            return False
    if row.get("reviewed_media") and row["reviewed_media"] != code:
        return False
    if code in rule.get("accept", ()):
        return True
    for event in reversed(rule.get("history", ())):
        if event.get("media") == code:
            return event.get("accepted") is True
    return history.get(key) == code


def reviewed_entry(row, pair, rules, history):
    """A display copy keeps automatic results and the original file snapshot intact."""
    if row.get("status") not in PRESENT_STATUSES or row.get("human_verified"):
        return row
    if manually_confirmed(row) or prior_choice(row, pair, rules, history):
        return dict(row, human_verified=True)
    return row


def file_missing(audit):
    return "missing_file" in ((audit or {}).get("codes") or ())


def recording_alert(row, audit=None):
    finding = audit if audit is not None else (row.get("audit") or {})
    if (
        any(code != "missing_file" for code in finding.get("codes") or ())
        or row.get("fingerprint_label") == "recording rejected manually"
    ):
        return True
    if manually_confirmed(row):
        return False
    return bool(
        row.get("decision_needs_review")
        or row.get("decision_failed_gates")
        or (row.get("audio_evidence") or {}).get("reason")
        or (not row.get("fingerprint_verified") and (row.get("fingerprint_confidence") or 0) > 0)
    )


def manually_confirmed(row):
    if (
        row.get("human_verified") is False
        or row.get("fingerprint_label") == "recording rejected manually"
    ):
        return False
    if row.get("reviewed_media"):
        identifier = media_id(row)
        return bool(identifier and row["reviewed_media"] == f"{platform(row)}:{identifier}")
    return bool(
        row.get("human_verified")
        or (
            row.get("status") in PRESENT_STATUSES
            and row.get("selection_method") == "manual"
            and not row.get("fallback_used")
        )
    )


def recording_confirmed(row):
    return manually_confirmed(row) or bool(row.get("fingerprint_verified"))


def fingerprint_message(row):
    if row.get("fingerprint_verified"):
        return "Confirmada"
    label = str(row.get("fingerprint_label") or "").split(" (alternate candidate)", 1)[0]
    if label in ("", "not attempted") or label.startswith("manual verify"):
        return "No comprobada"
    if label.startswith("disabled"):
        return {
            "disabled -- fpcalc not found": "Desactivada · falta fpcalc",
            "disabled -- --skip-fingerprint": "Desactivada por configuración",
        }.get(label, "Desactivada")
    if label.startswith("skipped"):
        return "Omitida por la puntuación de selección"
    if label.startswith("no match"):
        return "Sin coincidencia"
    return {
        "no_key": "Sin clave de AcoustID",
        "circuit_breaker_open": "AcoustID en pausa",
        "rate_limit_exceeded": "Límite de AcoustID",
        "fingerprint_error": "Error de comprobación",
        "max_retries_exceeded": "Se agotaron los reintentos",
        "recording rejected manually": "Rechazo manual",
    }.get(label, label)
