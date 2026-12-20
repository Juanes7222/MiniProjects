"""Bounded query refinement and compact, human-readable selection evidence."""

from __future__ import annotations

from collections import Counter

from .matching import media_id, norm, platform

REASONS = {
    "reference_not_confirmed": "La referencia local no confirma esta opción",
    "album_mismatch": "El álbum publicado difiere del de referencia",
    "different_recording": "El identificador de grabación difiere del solicitado",
    "conflicting_credits": "Las fuentes discrepan sobre los intérpretes",
    "conflicting_releases": "Compiten ediciones distintas sin confirmación",
    "different_credit": "Se acredita a otro intérprete",
    "different_artist_id": "El ID de artista corresponde a otro intérprete",
    "different_guest": "Participa otro artista invitado",
    "requested_version_absent": "No figura la versión solicitada",
    "backing_album": "El álbum contiene pistas de acompañamiento",
    "unconfirmed_artist": "No se pudo confirmar al intérprete",
    "user_rejected": "Grabación rechazada anteriormente",
    "wrong_id": "Existe una grabación fijada para este pedido",
    "alias_only": "Solo coincide el título alternativo",
    "partial_title": "Solo coincide parte del título",
    "weak_title": "El título principal es diferente",
    "unrequested_rerecorded": "Regrabación no solicitada",
    "unrequested_excerpt": "Extracto en vez de la grabación completa",
    "unrequested_remix": "Remezcla no solicitada",
    "unrequested_backing": "Pista instrumental no solicitada",
    "unrequested_medley": "Popurrí no solicitado",
    "unrequested_cover": "Versión de otro intérprete",
    "unconfirmed_album": "No se confirmó el álbum solicitado",
    "language_conflict": "Idioma diferente al solicitado",
    "guest_only": "El artista solo figura como invitado",
    "unresolved_performer": "Intérprete sin confirmar",
    "unresolved_translation": "Traducción sin resolver",
    "not_lead": "El crédito no corresponde a la voz principal",
    "low_score": "No alcanza el umbral de selección",
    "model_threshold": "La evaluación quedó bajo el umbral del modelo",
    "artist": "El modelo cuestiona la atribución al intérprete",
    "song": "El modelo identifica otra canción",
    "language": "El modelo identifica una traducción",
    "version": "El modelo indica otra versión",
    "unresolved_role": "No se confirmó el papel del artista",
    "unrequested_language_edition": "Edición en otro idioma",
    "unresolved_edition": "Edición sin confirmar",
    "unstable_answers": "Las respuestas del modelo varían entre rondas",
    "excerpt": "Solo se encontró un fragmento",
    "rerecorded": "El modelo detecta una regrabación",
    "remix": "El modelo detecta una remezcla",
    "unresolved_mix": "Mezcla sin confirmar",
    "comparison_budget": "Faltan preguntas para comparar finalistas",
    "question_budget": "Se agotó el límite de preguntas",
    "finalists_inconsistent": "La comparación cambia al invertir los finalistas",
    "finalists_unknown": "El modelo no distingue entre las dos opciones",
    "different_performances": "Las huellas de los finalistas corresponden a audios diferentes",
    "audio_unresolved": "La comparación acústica no confirma la misma interpretación",
    "fingerprint_match": "Coincidencia acústica de los dos finalistas",
    "same_listing": "Misma edición según el catálogo, sin confirmación acústica",
    "catalogue_duration": "Mismo álbum, créditos y duración similar en el catálogo",
    "standard_release": "Se priorizó la edición sin marcas de versión alternativa",
    "credited_track": "Pista de álbum con intérprete acreditado frente a una republicación",
    "album_before_collection": "Álbum del artista antes que recopilatorio",
    "earlier_release": "Edición anterior con créditos y duración coincidentes",
    "requested_album": "Coincide con el álbum de referencia",
    "corroborated_release": "ID y álbum coinciden con el catálogo de la auditoría local",
    "finalists_neither": "El modelo descartó ambas opciones",
}

EDITIONS = {
    "backing": "Pista instrumental",
    "cover": "Cover",
    "medley": "Popurrí",
    "remix": "Remezcla",
    "rerecorded": "Regrabación",
    "excerpt": "Fragmento",
    "remaster": "Remasterización",
    "acoustic": "Acústica",
    "live": "En vivo",
}


def reason_text(code):
    return REASONS.get(code, code.replace("_", " "))


def rejection(row, threshold):
    if row.get("_review_reason"):
        return row["_review_reason"]
    if row.get("_decision_failed_gates"):
        return row["_decision_failed_gates"][0]
    if row.get("_release_conflict"):
        return "conflicting_releases"
    if row.get("_decision_evaluated") and row.get("_decision_approved") is False:
        return "model_threshold"
    for key in row.get("_score_breakdown") or {}:
        if key.startswith("hard_reject_"):
            return key.removeprefix("hard_reject_")
    if row.get("_heuristic_score", row.get("_composite_score", 0)) < threshold:
        return "low_score"
    return None


def plan_queries(artist, song, ranked, threshold, album, rule, already, hint=None):
    """One additional round, at most two new search strings. Never infer a new artist."""
    eligible = [r for r, score, _ in ranked if score >= threshold and not r.get("_review_reason")]
    top = eligible[0] if eligible else {}
    if top.get("_confirmed") or rule.get("youtube_id"):
        return {}
    if (
        top
        and not top.get("_fp_risk")
        and (
            len(eligible) > 1
            or (
                top.get("_artist_credit")
                and top.get("_title_similarity") == 1
                and top.get("album")
                and not top.get("_required_recording")
            )
        )
    ):
        return {}
    reasons = Counter(filter(None, (rejection(row, threshold) for row, _, _ in ranked)))
    a, s = (str(x).replace('"', " ").strip() for x in (artist, song))
    base = f'"{s}" "{a}"'
    candidates = []
    if album:
        candidates.append(f'{base} "{album}"')
    if top.get("_release_conflict") or reasons["album_mismatch"] or reasons["unconfirmed_album"]:
        trigger = "ediciones en conflicto"
        candidates.append(base + " álbum original")
    elif top.get("_language_hint") or reasons["alias_only"] or reasons["language_conflict"]:
        trigger = "posible traducción"
        lang = rule.get("language") or ""
        language = {"es": "español", "pt": "português", "en": "english"}.get(lang, lang)
        candidates.append(base + " " + (language or "versión original"))
    elif top.get("_role_risk") or any(
        reasons[k]
        for k in (
            "guest_only",
            "different_credit",
            "unconfirmed_artist",
            "conflicting_credits",
            "not_lead",
        )
    ):
        trigger = "intérprete dudoso"
        candidates.append(f'"{a}" "{s}" Topic')
    elif any(
        k.startswith("unrequested_")
        or k in {"backing_album", "cover", "karaoke", "instrumental", "remix"}
        for k in reasons
    ):
        trigger = "versión no solicitada"
        candidates.append(base + " original audio")
    elif not top:
        trigger = "sin coincidencia válida"
        candidates.append(f'"{s}" {a} audio oficial')
    else:
        trigger = "finalistas cercanos" if len(eligible) > 1 else "evidencia limitada"
        candidates.append(base + " álbum")
    if hint:
        canonical = hint["title"].replace('"', " ").strip()
        release = (album or hint.get("album") or "").replace('"', " ").strip()
        alternative = f'"{canonical}" "{a}"'
        if release:
            alternative += f' "{release}"'
        if norm(alternative.replace('"', "")) not in {norm(q.replace('"', "")) for q in already}:
            candidates.insert(0, alternative)
            trigger += " · catálogo"
    candidates.extend([base, base + " audio oficial"])
    seen = {norm(q.replace('"', "")) for q in already}
    queries = []
    for query in candidates:
        key = norm(query.replace('"', ""))
        if key not in seen:
            queries.append(query)
            seen.add(key)
        if len(queries) == 2:
            break
    return dict(trigger=trigger, queries=queries, eligible_before=len(eligible)) if queries else {}


def trace_selection(ranked, winner, threshold):
    counts = Counter()
    for row, _, _ in ranked:
        if row is winner and not row.get("_release_conflict"):
            continue
        reason = rejection(row, threshold)
        if reason:
            counts[reason] += 1
    trace = {"considered": len(ranked), "excluded": dict(counts.most_common(5))}
    if not winner:
        return trace
    trace["selected"] = media_id(winner)
    trace["source"] = platform(winner)
    trace["editions"] = winner.get("_edition_tags", [])
    if winner.get("_confirmed"):
        trace["basis"] = "selección humana"
    elif (winner.get("_decision_comparison") or {}).get("abstention") or (
        winner.get("_decision_comparison") or {}
    ).get("result") in {
        "fingerprint_match",
        "same_listing",
    }:
        trace["basis"] = reason_text(winner["_decision_comparison"]["result"])
    elif winner.get("_decision_evaluated"):
        trace["basis"] = "evaluación del modelo"
    else:
        trace["basis"] = "clasificación heurística"
    breakdown = winner.get("_heuristic_breakdown") or winner.get("_score_breakdown") or {}
    trace["signals"] = sorted(
        (key for key, value in breakdown.items() if value > 0), key=lambda k: -breakdown[k]
    )[:4]
    if winner.get("_competition"):
        trace["competition"] = winner["_competition"]
    return trace
