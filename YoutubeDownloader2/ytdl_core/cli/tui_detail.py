"""Plain metadata is appended to Rich Text, never parsed as markup."""

from __future__ import annotations

from rich.text import Text

from ..active_review import priority
from ..adaptive import EDITIONS, reason_text
from ..state import PRESENT_STATUSES
from ..utils import format_duration
from .review_status import (
    file_missing,
    fingerprint_message,
    manually_confirmed,
    recording_alert,
    recording_confirmed,
)
from .tui_events import failure_code, plain

FAILURES = {
    "no_results": ("Sin resultados", "La búsqueda no devolvió grabaciones válidas."),
    "connection_reset": (
        "Conexión cortada",
        "La transferencia se interrumpió. Se conservará el archivo parcial si está disponible.",
    ),
    "http_429": ("HTTP 429", "La fuente ha limitado la frecuencia de las solicitudes."),
    "timeout": ("Tiempo agotado", "El servidor no respondió a tiempo."),
    "server_error": ("Error remoto", "La fuente devolvió un error del servidor."),
    "http_403": (
        "HTTP 403",
        "El servidor denegó el acceso al archivo. Puedes reintentar más tarde.",
    ),
    "drm": ("DRM", "La grabación está protegida por DRM."),
    "no_match": ("Sin elección", "Ningún candidato superó la verificación de la grabación."),
    "model_error": ("Error de IA", "El modelo no pudo evaluar los candidatos."),
}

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
    "network_wait": "Espera de red",
    "search": "Búsqueda",
    "verify": "Verificación",
    "post": "Posproceso",
    "download": "Descarga",
    "inference": "Inferencia",
    "catalog": "Catálogo",
    "ranking": "Clasificación",
    "retrieval": "Fuentes",
    "fingerprint": "Huella",
    "audio": "Análisis de audio",
    "reference": "Comparación de ediciones",
    "transfer": "Transferencia",
    "conversion": "Procesamiento de yt-dlp",
    "backoff": "Espera por reintentos",
    "finalize": "Guardado y etiquetas",
    "throttle": "Espera por recursos",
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
    status = row.get("status", "pending")
    if status == "preview" and row.get("decision_needs_review"):
        return "Revisar propuesta"
    if status == "verified" and not recording_confirmed(row):
        return "Comprobada"
    if status == "failed":
        code = row.get("failure_code") or failure_code(row)
        if code in FAILURES:
            return FAILURES[code][0]
    return LABELS.get(status, status)


def details(
    pair, row, candidates, index, timeline, accent, advanced=True, live=None, *, statuses=None
):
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
            line("Veto · " + ", ".join(map(reason_text, gates)), "bold yellow")

    line(pair[1], "bold")
    line(pair[0], accent)
    audit = row.get("audit") or {}
    missing = file_missing(audit)
    if statuses:
        field("Biblioteca", statuses[0])
        field("Ejecución", statuses[1])
    else:
        line("Sin archivo" if missing else label(row), "bold")
    if row.get("status") in PRESENT_STATUSES or row.get("file_path"):
        if row.get("fingerprint_label") == "recording rejected manually":
            line("Grabación rechazada manualmente", "yellow")
        elif recording_alert(row, audit):
            line("Grabación con alerta · conviene comprobar la versión", "yellow")
        elif manually_confirmed(row):
            line("Ya elegiste esta grabación", "green")
        elif recording_confirmed(row):
            line("Grabación confirmada", "green")
        else:
            line("Grabación sin confirmación independiente", "dim")
    if live:
        for text in live:
            line(text)
    code = row.get("failure_code") or failure_code(row)
    if row.get("status") == "failed" and code in FAILURES:
        if code == "http_403" and row.get("final_candidate_id"):
            line("Grabación elegida · falló la descarga", "yellow")
        line(FAILURES[code][1], "yellow")
        if code == "no_match" and "rejected on " in str(row.get("reason")):
            reason = row["reason"].split("rejected on ", 1)[1].split(";", 1)[0]
            line(reason_text(reason), "yellow")
    elif row.get("reason"):
        line(row["reason"], "yellow")
    if manually_confirmed(row):
        reasons = audit.get("reasons")
    else:
        reasons = row.get("review_reasons") or priority({"entry": row, "audit": audit})[1]
    field("Prioridad de revisión", row.get("review_priority"))
    if reasons:
        line(" · ".join(reasons), "yellow" if missing or recording_alert(row) else "dim")
    if audit.get("related"):
        field("También aparece en", " · ".join(audit["related"]))
    trace = row.get("selection_trace") or {}
    proposal = row.get("status") == "preview"
    if trace:
        section("DECISIÓN")
        if trace.get("proposed"):
            line("Primera opción pendiente de verificación", "yellow")
        field("Candidatos", trace.get("considered"))
        if trace.get("evaluated") == 0:
            line("Ningún candidato pasó los filtros previos al modelo.", "yellow")
        elif trace.get("evaluated"):
            field("Evaluados por el modelo", trace["evaluated"])
        if trace.get("catalogue_lookup"):
            field("ID recuperado de la auditoría", trace["catalogue_lookup"])
        field("Criterio", trace.get("basis"))
        for check in trace.get("audio_checks", []):
            verdict = {
                "match": "Coincide",
                "different": "Diferente",
                "uncertain": "Parcial",
                "insufficient": "Insuficiente",
            }.get(check["verdict"], "Sin muestra")
            field("Huella · " + check["id"], verdict)
        if trace.get("editions"):
            field("Edición", " · ".join(EDITIONS.get(k, k) for k in trace["editions"]))
        competition = trace.get("competition") or {}
        if competition.get("runner"):
            field("Alternativa", competition["runner"])
            field("Diferencia de puntuación", competition.get("gap"))
        if trace.get("signals"):
            field(
                "A favor", " · ".join(SIGNALS.get(k, k.replace("_", " ")) for k in trace["signals"])
            )
        if trace.get("trigger"):
            field("Segunda búsqueda", trace["trigger"])
            field("Nuevos candidatos", trace.get("added"))
            if advanced:
                for query in trace.get("queries", []):
                    line(query, "dim")
        for code, count in (trace.get("excluded") or {}).items():
            field(str(count), reason_text(code))
    match = row.get("matched_title") or row.get("source_title")
    if match or row.get("source") or row.get("file_path") or row.get("status") in PRESENT_STATUSES:
        section("GRABACIÓN")
        if match:
            line(match)
        field("Canal", row.get("channel") or row.get("uploader"))
        field("Fuente", row.get("source"))
        field("Álbum", row.get("album"))
        field("Año", row.get("year"))
        if row.get("duration_seconds"):
            field("Duración", format_duration(row["duration_seconds"]))
        if manually_confirmed(row):
            field("Revisión manual", "Confirmada")
        if not proposal:
            field("Huella acústica", fingerprint_message(row))
        if row.get("final_candidate_id"):
            field("ID propuesto" if proposal else "ID elegido", row["final_candidate_id"])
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
            from ..audio_match import describe

            field("Referencia", describe(row["audio_evidence"]))
            field("Audio", row["audio_evidence"].get("reason"))
    if candidates:
        section(f"CANDIDATOS   {index + 1}/{len(candidates)}    [  ]")
        for n, c in enumerate(candidates):
            if abs(index - n) > 1:
                continue
            chosen = c.get("id") and c["id"] == row.get("final_candidate_id")
            score = f"{c['score']} pts   " if c.get("score") is not None else ""
            line(
                f"{'▸' if n == index else ' '} {n + 1}   {score}{c.get('title') or '—'}",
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
                    line(
                        "Coincide con la propuesta" if proposal else "Coincide con la selección",
                        "green",
                    )
                else:
                    field("Artista", c.get("artist"))
                    field("Álbum", c.get("album"))
                    field("ID", c.get("id"))
                if c.get("review") and c["review"] not in (c.get("gates") or []):
                    line(reason_text(c["review"]), "yellow")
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
            field("Espera por recursos", (row.get("queue_ms") or {}).get("throttle"))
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
