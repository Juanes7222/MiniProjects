"""Plain metadata is appended to Rich Text, never parsed as markup."""

from __future__ import annotations

from rich.text import Text

from ..active_review import priority
from ..utils import format_duration
from .tui_events import plain

LABELS = {
    "downloaded": "Descargada",
    "failed": "Fallida",
    "skipped": "Omitida",
    "verified": "Verificada",
    "preview": "Propuesta",
    "unmatched": "Sin propuesta",
    "pending": "En cola",
    "rejected": "Rechazada",
}
STAGES = {
    "search": "Búsqueda",
    "verify": "Verificación",
    "post": "Posproceso",
    "download": "Descarga",
    "inference": "Inferencia",
    "catalog": "Catálogo",
    "ranking": "Clasificación",
    "retrieval": "Fuentes",
    "fingerprint": "Huella",
}
SIGNALS = {
    "base_match": "Coincidencia inicial",
    "official_ytmusic_api": "YouTube Music",
    "official_audio": "Audio oficial",
    "official_video": "Video oficial",
    "catalog_match": "Catálogo",
    "artist_match": "Artista",
    "title_specificity": "Precisión del título",
    "query_consensus": "Consenso de búsquedas",
    "cross_source_consensus": "Consenso de fuentes",
    "trusted_channel": "Confianza en el canal",
    "artist_in_channel": "Artista en el canal",
    "topic_channel": "Canal temático",
    "vevo_channel": "Canal VEVO",
    "duration_exact": "Duración exacta",
    "duration_close": "Duración similar",
    "duration_mismatch": "Duración distinta",
    "lyrics_penalty": "Video con letra",
    "remaster_penalty": "Remasterización",
    "reference_album": "Álbum de referencia",
    "reference_recording": "Grabación de referencia",
    "uncertain_lead": "Intérprete dudoso",
    "edition_uncertain": "Edición dudosa",
    "alternate_master": "Otra masterización",
    "learned_rank": "Clasificación aprendida",
    "title": "Título",
    "artist": "Artista",
    "language": "Idioma",
    "version": "Versión",
    "performer": "Intérprete",
    "original": "Original",
}


def label(row):
    if row.get("fingerprint_label") == "recording rejected manually":
        return "Rechazada"
    if row.get("decision_needs_review") and row.get("status") != "failed":
        return "Revisar"
    status = row.get("status", "pending")
    return LABELS.get(status, status)


def details(pair, row, candidates, index, timeline, accent, advanced=True):
    title = "bold " + accent
    out = Text()

    def line(value, style=""):
        out.append(plain(value) + "\n", style)

    def section(name):
        out.append("\n")
        line(name, title)

    def field(name, value):
        if value is not None and value != "":
            out.append(name + "  ", "dim")
            line(value)

    def metrics(mapping):
        for key, val in (mapping or {}).items():
            field(
                SIGNALS.get(key, key.replace("_", " ")),
                f"{val:.2f}" if isinstance(val, float) else val,
            )

    def model(score, acceptance, gates):
        if score is not None:
            field("Puntos del modelo", f"{score:.3f}")
        if acceptance is not None:
            field("Aceptación calibrada", f"{acceptance:.1%}")
        if gates:
            line("Veto · " + ", ".join(gates), "bold yellow")

    line(pair[1], "bold")
    line(pair[0], accent)
    line(label(row), "bold")
    if row.get("reason"):
        line(row["reason"], "yellow")
    reasons = priority({"entry": row})[1]
    if reasons:
        line(" · ".join(reasons), "yellow")
    match = row.get("matched_title") or row.get("source_title")
    if match or row.get("source") or row.get("file_path"):
        section("GRABACIÓN")
        if match:
            line(match)
        field("Canal", row.get("channel") or row.get("uploader"))
        field("Fuente", row.get("source"))
        field("Álbum", row.get("album"))
        field("Año", row.get("year"))
        if row.get("duration_seconds"):
            field("Duración", format_duration(row["duration_seconds"]))
        if row.get("human_verified"):
            line("Confirmada manualmente", "green")
        elif row.get("fingerprint_verified"):
            line("Huella confirmada", "green")
        elif row.get("status") != "preview":
            field("Huella", row.get("fingerprint_label") or "Sin confirmar")
        if row.get("final_candidate_id"):
            field("ID elegido", row["final_candidate_id"])
        if row.get("heuristic_score") is not None:
            field("Heurística", row["heuristic_score"])
        if row.get("decision_probability") is not None:
            field("Motor", row.get("decision_provider"))
        model(
            row.get("decision_probability"),
            row.get("acceptance_probability"),
            row.get("decision_failed_gates"),
        )
        if row.get("audio_evidence"):
            field("Audio", row["audio_evidence"].get("reason"))
    if candidates:
        section(f"CANDIDATOS   {index + 1}/{len(candidates)}    [  ]")
        for n, c in enumerate(candidates):
            if abs(index - n) > 1:
                continue
            chosen = c.get("id") and c["id"] == row.get("final_candidate_id")
            line(
                f"{'▸' if n == index else ' '} {n + 1}   {c['score']} pts   {c['title'] or '—'}",
                title if n == index else "",
            )
            if n == index:
                line(
                    " · ".join(
                        str(s)
                        for s in (
                            c.get("channel"),
                            c.get("source"),
                            format_duration(c["duration"]) if c.get("duration") else None,
                        )
                        if s
                    ),
                    "dim",
                )
                if chosen:
                    line("Coincide con la selección", "green")
                else:
                    field("Artista", c.get("artist"))
                    field("Álbum", c.get("album"))
                    field("ID", c.get("id"))
                if c.get("review"):
                    line(c["review"], "yellow")
                model(c.get("model"), c.get("acceptance"), c.get("gates"))
                if advanced:
                    metrics(c.get("dimensions"))
                    metrics(c.get("breakdown"))
    if advanced:
        if (
            row.get("decision_dimensions")
            or row.get("score_breakdown")
            or row.get("heuristic_breakdown")
        ):
            section("SEÑALES DE LA SELECCIÓN")
            field("Umbral", row.get("decision_threshold"))
            metrics(row.get("decision_dimensions"))
            metrics(row.get("score_breakdown") or row.get("heuristic_breakdown"))
        if row.get("stage_ms"):
            section("TIEMPOS   ·   ms")
            for stage, ms in row["stage_ms"].items():
                wait = (row.get("queue_ms") or {}).get(stage, 0)
                field(
                    STAGES.get(stage, stage),
                    f"{ms:,.0f}" + (f"   espera {wait:,.0f}" if wait else ""),
                )
        if timeline:
            section("ACTIVIDAD")
            for stamp, event in timeline:
                field(stamp, event)
        if row.get("file_path"):
            section("ARCHIVO")
            line(row["file_path"])
    return out
