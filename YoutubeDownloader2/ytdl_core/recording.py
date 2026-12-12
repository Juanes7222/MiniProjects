"""Adaptive recording contract. Keep model judgements separate from ranking points."""

from __future__ import annotations

from statistics import mean

from . import decision_questions as dq
from .matching import norm, VERSION_WORDS

VERSION = 4
PERFORMER = {
    "requested": "Explicit performer credit for the requested artist.",
    "other": "A different lead performer is explicitly credited.",
    "conflict": "The available performer credits contradict each other.",
    "unknown": "No explicit performer credit. A publisher or songwriter alone is insufficient.",
}
LANGUAGE = {
    "translated": "The recording is performed in another language than requested.",
    "same": "Same language, possibly with a translated title.",
    "unknown": "Insufficient evidence of the language sung.",
}
FORM = {
    "studio": "Studio performance",
    "live": "Live performance",
    "backing": "Backing track without lead vocal",
    "medley": "Several songs combined",
    "cover": "Cover by a different performer",
    "unknown": "No explicit performance type",
}


def choice(dialect, candidate, prompt, options):
    return {
        "type": dialect.choice,
        "instructions": {"question": prompt, "candidate": candidate},
        "criteria": options,
    }


def questions_for(row, dialect, metadata):
    title = {
        "main_title": row["_main_title"],
        "original": row["title"],
        "alias": row.get("_alias", ""),
    }
    credit = {
        "title": row["title"],
        "credits": row.get("artists") or [],
        "source": row.get("_source"),
        "publisher": row.get("channel"),
    }
    questions = {
        "song": {
            "type": dialect.noul,
            "instructions": {
                "candidate": title,
                "question": "Does the main title identify the requested song?",
            },
            "criteria": {
                "true": "Same title allowing spelling, punctuation or artist credits.",
                "false": "Different song, shared words only, or only the alias matches.",
            },
        },
        "artist": choice(
            dialect,
            credit,
            "Who is explicitly credited as the lead performer of this recording?",
            PERFORMER,
        ),
    }
    details = {
        **title,
        "album": row.get("album"),
        "description": (row.get("description") or "")[:260],
    }
    if row.get("_edition_risk") or metadata.get("language"):
        questions["language"] = choice(
            dialect,
            details,
            "Does the metadata identify a translated performance rather than just an alternate title?",
            LANGUAGE,
        )
    if row.get("_alias") or VERSION_WORDS.search(norm(row["title"])) or row.get("description"):
        questions["version"] = choice(
            dialect,
            details,
            "Which performance type is explicitly indicated by the metadata?",
            FORM,
        )
    return questions


def _distribution(client, answer, key, options):
    from .jev import JevEvaluationError

    values = answer.get("probabilities") if isinstance(answer, dict) else None
    if not isinstance(values, dict) or set(values) != set(options):
        raise JevEvaluationError(f"Missing choice probabilities for {key}")
    distribution = {k: client._scalar(v, key) for k, v in values.items()}
    if abs(sum(distribution.values()) - 1.0) > 0.01:
        raise JevEvaluationError(f"Invalid choice distribution for {key}")
    return distribution


def _judge(client, row, song, metadata, samples, runs):
    dims = {key: mean(values) for key, values in samples.items()}
    spread = max(max(values) - min(values) for values in samples.values())
    failed = []
    if dims["song"] < client.gate_floors.get("song", 0.22):
        failed.append("song")
    if dims["artist.other"] + dims["artist.conflict"] >= 0.5:
        failed.append("artist")
    elif (
        dims["artist.unknown"] >= 0.5
        and not row.get("_validated_channel")
        and not row.get("_artist_credit")
    ):
        failed.append("unresolved_performer")
    if dims.get("language.translated", 0) >= 0.5:
        failed.append("language")
    if row.get("_edition_risk") and dims.get("language.unknown", 0) >= 0.5:
        failed.append("unresolved_edition")
    for kind, terms in (
        ("medley", ("medley", "popurri")),
        ("backing", ("pista", "instrumental", "karaoke")),
        ("cover", ("cover",)),
    ):
        if dims.get("version." + kind, 0) >= 0.5 and not any(
            t in norm(song).split() for t in terms
        ):
            failed.append("version")
    # Only compare known release attributes. Missing values carry zero weight.
    features = [
        (0.4, dims["song"]),
        (0.3, dims["artist.requested"] + 0.5 * dims["artist.unknown"]),
        (0.3, row["_title_similarity"]),
    ]
    for field, weight in (("album", 0.2), ("year", 0.05), ("genre", 0.03)):
        if metadata.get(field) and row.get(field):
            features.append((weight, float(norm(str(metadata[field])) == norm(str(row[field])))))
    score = sum(w * x for w, x in features) / sum(w for w, _ in features)
    heuristic = row["_composite_score"]
    provenance = dq.provenance_signal(row, metadata["artist"])
    rank = score + min(300, max(0, heuristic)) / 1500 + dq.provenance_bonus(provenance) / 3
    approved = not failed and score >= client.threshold
    return dict(
        row,
        _heuristic_score=heuristic,
        _heuristic_breakdown=row["_score_breakdown"],
        _decision_provider=client.provider_name,
        _decision_contract=VERSION,
        _decision_evaluated=True,
        _decision_eligible=not failed,
        _decision_approved=approved,
        _decision_failed_gates=failed,
        _decision_dimensions=dims,
        _decision_score=score,
        _decision_probability=score,
        _decision_ranking_score=rank,
        _decision_threshold=client.threshold,
        _decision_spread=spread,
        _decision_stable=spread <= client.stable_spread,
        _decision_stability_measured=runs > 1,
        _decision_runs=runs,
        _decision_samples=samples["song"],
        _decision_provenance=provenance,
        _decision_selected=False,
        _composite_score=round(score * 100) if not failed else 0,
    )


def select_recording(client, artist, song, candidates, reference, runs):
    metadata = {**(reference or {}), "artist": artist}
    state = dq.target_state(artist, song, metadata)
    if metadata.get("language"):
        state["target"]["language"] = metadata["language"]
    questions, kept, skipped = {}, [], []
    for row in candidates:
        if (
            row.get("_review_reason")
            or row["_composite_score"] <= dq.HARD_REJECT_SCORE
            or len(kept) >= client.max_candidates
        ):
            skipped.append(row)
            continue
        prompts = questions_for(row, client.dialect, metadata)
        if len(questions) + len(prompts) > client.max_questions:
            skipped.append(row)
            continue
        key = f"candidate_{len(kept)}"
        questions.update({dq.question_id(key, d): q for d, q in prompts.items()})
        kept.append((row, key, {"song": []}))
    model = getattr(client, "model", None)
    if not kept:
        return None, client._unevaluated(skipped)
    for _ in range(runs):
        answers = client._evaluate(state, questions, model)
        for _, key, samples in kept:
            for kind in ("song", "artist", "language", "version"):
                qid = dq.question_id(key, kind)
                if qid not in questions:
                    continue
                answer = answers.get(qid)
                if kind == "song":
                    samples[kind].append(client._probability(answer, qid))
                else:
                    dist = _distribution(client, answer, qid, questions[qid]["criteria"])
                    for opt, value in dist.items():
                        samples.setdefault(f"{kind}.{opt}", []).append(value)
    judged = [_judge(client, row, song, metadata, samples, runs) for row, _, samples in kept]
    judged.sort(
        key=lambda r: (
            r["_decision_approved"],
            r["_decision_eligible"],
            r["_decision_stable"],
            r["_decision_ranking_score"],
        ),
        reverse=True,
    )
    if (
        len(judged) > 1
        and judged[1]["_decision_approved"]
        and len(questions) < client.max_questions
        and not (
            judged[0].get("artist_ids")
            and judged[0].get("artist_ids") == judged[1].get("artist_ids")
            and norm(judged[0]["title"]) == norm(judged[1]["title"])
        )
        and abs(judged[0]["_decision_ranking_score"] - judged[1]["_decision_ranking_score"]) < 0.05
    ):
        labels = {
            key: str(
                {k: r.get(k) for k in ("title", "channel", "artists", "album", "year", "duration")}
            )
            for key, r in zip(("A", "B"), judged[:2], strict=True)
        }
        labels.update(neither="Neither recording matches", unknown="Insufficient evidence")
        qid = dq.choice_id()
        prompt = {
            "type": client.dialect.choice,
            "instructions": "Which recording best matches the requested edition, lead performer, language and release?",
            "criteria": labels,
        }
        result = client._evaluate(state, {qid: prompt}, model)
        dist = _distribution(client, result.get(qid), qid, labels)
        for key, r in zip(("A", "B"), judged[:2], strict=True):
            r["_decision_choice_probability"] = dist[key]
        if dist["neither"] >= 0.5 or dist["unknown"] >= 0.5:
            for r in judged:
                r["_decision_approved"] = False
                r["_decision_eligible"] = False
                r["_decision_failed_gates"].append("finalists")
        elif dist["B"] > dist["A"] and dist["B"] >= 0.5:
            judged[0], judged[1] = judged[1], judged[0]
    best = judged[0] if judged[0]["_decision_approved"] else None
    if best:
        best["_decision_selected"] = True
    return best, [
        (r, r["_composite_score"], r["_score_breakdown"]) for r in judged
    ] + client._unevaluated(skipped)
