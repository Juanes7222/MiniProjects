"""Present the evidence about a recording independently of its transfer status."""

from __future__ import annotations


def file_missing(audit):
    return "missing_file" in ((audit or {}).get("codes") or ())


def recording_alert(row, audit=None):
    finding = audit if audit is not None else (row.get("audit") or {})
    if (
        any(code != "missing_file" for code in finding.get("codes") or ())
        or row.get("decision_needs_review")
        or row.get("fingerprint_label") == "recording rejected manually"
    ):
        return True
    if manually_confirmed(row):
        return False
    return bool(
        row.get("decision_failed_gates")
        or (row.get("audio_evidence") or {}).get("reason")
        or (
            not row.get("fingerprint_verified")
            and (row.get("fingerprint_confidence") or 0) > 0
        )
    )


def manually_confirmed(row):
    return bool(
        row.get("human_verified")
        or (row.get("status") == "verified" and row.get("selection_method") == "manual")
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
