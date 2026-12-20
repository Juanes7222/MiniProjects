"""Adaptive recording contract. Keep model judgements separate from ranking points."""

from __future__ import annotations

from statistics import mean

from . import decision_questions as dq
from .catalogue_choice import resolve_catalogue
from .matching import guest, norm, VERSION_WORDS
from .question_evidence import inspect_metadata

from .editions import prefer_original, same_recording, unresolved

VERSION = 7
PERFORMER = {
    "requested": "Requested artist is the lead performer in the track credits or title.",
    "shared": "Explicit co-lead or equal duet partner.",
    "guest": "Only a featured guest on another artist's performance.",
    "author": "Only a composer, producer, publisher or songwriter.",
    "other": "A different lead performer is explicitly credited.",
    "conflict": "The available performer credits contradict each other.",
    "unknown": "No explicit performer credit. A publisher or songwriter alone is insufficient.",
}
LANGUAGE = {
    "translated": "The recording is performed in another language than requested.",
    "same": "Performance in the requested language.",
    "alias": "Only the alternate title is translated.",
    "bilingual": "Explicitly bilingual performance.",
    "unknown": "Insufficient evidence of the language sung.",
}
FORM = {
    "standard": "Single song with the original lead vocals, live or in studio",
    "backing": "Backing track without lead vocal",
    "medley": "Several songs combined",
    "cover": "Cover by a different performer",
    "unknown": "Vocal performance or song count is unclear",
}
RELEASE = {
    "original": "Original performance or explicitly unchanged reissue of that performance",
    "remaster": "Same performance with remastered sound",
    "remix": "New mix or rearrangement",
    "rerecorded": "Different performance, including an explicit re-recording",
    "unknown": "No explicit evidence identifying the master",
}
LENGTH = {
    "full": "Complete performance is explicitly documented",
    "excerpt": "Radio edit, short preview, excerpt or other shortened recording",
    "unknown": "Cannot tell from the text. A duration alone is inconclusive",
}


def choice(dialect, candidate, prompt, options):
    return {
        "type": dialect.choice,
        "instructions": {"question": prompt, "candidate": candidate},
        "criteria": options,
    }


def questions_for(row, dialect, metadata):
    evidence = row["_question_evidence"]
    notes = evidence["notes"]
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
        "roles": row.get("artist_roles") or [],
        "credit_note": notes["artist"],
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
            "Who sings this recording? Identify the requested artist's role from performer credits, roles and the byline. A distributor, channel or writer credit alone does not establish a vocalist.",
            PERFORMER,
        ),
    }
    details = {
        **title,
        "album": row.get("album"),
        "duration_seconds": row.get("duration"),
        "year": row.get("year"),
        "language": row.get("language"),
        "reference_album": metadata.get("album"),
    }
    if (
        row.get("_risk_before_release", row.get("_edition_risk"))
        or row.get("_language_hint")
        or metadata.get("language")
        or notes["language"]
    ):
        questions["language"] = choice(
            dialect,
            dict(details, language_note=notes["language"]),
            "Is this a translated performance, a bilingual performance or just a translated title? Use explicit evidence of the language sung.",
            LANGUAGE,
        )
    if (
        row.get("_alias")
        or row.get("_release_conflict")
        or row.get("_language_hint")
        or VERSION_WORDS.search(norm(row["title"]))
        or notes["version"]
        or VERSION_WORDS.search(norm(row.get("album") or ""))
    ):
        questions["version"] = choice(
            dialect,
            dict(details, performance_note=notes["version"]),
            "Does this recording contain the requested vocal performance of one song? Live and studio versions can both be instrumental.",
            FORM,
        )
    if evidence["release"]:
        questions["release"] = choice(
            dialect,
            dict(details, master_note=notes["release"]),
            "Does the note explicitly identify this upload as a remix? Ignore references to other uploads."
            if evidence["mix_hint"]
            else "Which performance does this release contain? Use explicit credits for a new take, remaster or remix. A later date, compilation or different uploader alone is inconclusive.",
            {
                "remix": "This recording is a remix, including a remix of a live performance.",
                "original": "Unmixed original or remaster. The remix is denied or refers to another upload.",
                "unknown": "Unclear which recording the note describes.",
            }
            if evidence["mix_hint"]
            else RELEASE,
        )
    if evidence["length"]:
        questions["length"] = choice(
            dialect,
            dict(details, reference_seconds=evidence["duration"], length_note=notes["length"]),
            "Does the description explicitly indicate a shortened performance? Do not infer this from seconds alone.",
            LENGTH,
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
    evidence = row["_question_evidence"]
    failed = list(evidence["issues"])
    if dims["song"] < client.gate_floors.get(
        "recording_title", max(0.50, client.gate_floors.get("song", 0.22))
    ):
        failed.append("song")
    lead = dims["artist.requested"] + dims["artist.shared"]
    if sum(dims["artist." + key] for key in ("other", "conflict", "guest", "author")) >= 0.5:
        failed.append("artist")
    elif lead < 0.5 and not row.get("_validated_channel") and not row.get("_artist_credit"):
        failed.append("unresolved_performer")
    if row.get("_role_risk") and lead < 0.75:
        failed.append("unresolved_role")
    if row.get("_language_hint") and row.get("_edition_risk"):
        failed.append("unrequested_language_edition")
    if row.get("_release_conflict") and not row.get("_required_recording"):
        failed.append("conflicting_releases")
    if dims.get("language.translated", 0) >= 0.5:
        failed.append("language")
    elif (
        evidence["translation_hint"]
        and sum(dims.get("language." + kind, 0) for kind in ("same", "alias", "bilingual")) <= 0.5
    ):
        failed.append("unresolved_translation")
    if (
        row.get("_risk_before_release", row.get("_edition_risk"))
        and not row.get("_required_recording")
        and dims.get("language.unknown", 0) >= 0.5
    ):
        failed.append("unresolved_edition")
    if runs > 1 and spread > client.stable_spread:
        failed.append("unstable_answers")
    wanted = norm(song)
    if dims.get("length.excerpt", 0) >= 0.5 and not any(
        t in wanted.split() for t in ("edit", "recorte", "fragmento", "excerpt")
    ):
        failed.append("excerpt")
    if dims.get("release.rerecorded", 0) >= 0.5 and not any(
        t in wanted for t in ("regrab", "rerecord", "nueva grabacion")
    ):
        failed.append("rerecorded")
    if dims.get("release.remix", 0) >= 0.5 and not {"remezcla", "remix"}.intersection(
        wanted.split()
    ):
        failed.append("remix")
    elif evidence["mix_hint"] and dims.get("release.original", 0) <= 0.5:
        failed.append("unresolved_mix")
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
        (0.3, lead + 0.5 * dims["artist.unknown"]),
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
    if approved and row.get("_role_risk"):
        row = dict(row, _role_risk=False)
    return dict(
        row,
        _heuristic_score=heuristic,
        _heuristic_breakdown=row["_score_breakdown"],
        _decision_provider=client.provider_name,
        _decision_model=getattr(client, "_discovered_model", None)
        or getattr(client, "model", None),
        _decision_contract=VERSION,
        _decision_questions=list(dict.fromkeys(key.split(".")[0] for key in samples)),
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


def _answers(client, state, questions, model, runs):
    if hasattr(type(client), "recording_batch"):
        return client.recording_batch(state, questions, model, runs)
    return client._evaluate(state, questions, model)


def _same_listing(a, b):
    """Two independently eligible entries for one catalogue issue, not audio proof."""
    if any(
        unresolved(row)
        or not row.get("_artist_credit")
        or row.get("_source") not in {"ytmusic_api", "ytmusic_album"}
        or row.get("_title_similarity") != 1
        or row.get("_credit_conflict")
        or row.get("_review_reason")
        or not row.get("_decision_approved")
        for row in (a, b)
    ):
        return False
    for key in ("recording_id", "album_id", "language", "year"):
        if a.get(key) and b.get(key) and str(a[key]) != str(b[key]):
            return False
    return bool(
        a.get("artist_ids")
        and a["artist_ids"] == b.get("artist_ids")
        and [norm(n) for n in a["artists"]] == [norm(n) for n in b["artists"]]
        and a.get("_main_title")
        and a["_main_title"] == b.get("_main_title")
        and guest(a["title"]) == guest(b["title"])
        and a.get("duration")
        and a["duration"] == b.get("duration")
        and norm(a.get("album") or "")
        and norm(a["album"]) == norm(b.get("album") or "")
        and set(a.get("_edition_tags", ())) == set(b.get("_edition_tags", ()))
    )


def _tie_result(pair, reason):
    for row in pair:
        comparison = row.setdefault("_decision_comparison", {"votes": []})
        comparison["result"] = reason
    # A release-specific catalogue entry carries the album's documented credits.
    if pair[1].get("_source") == "ytmusic_album" and pair[0].get("_source") != "ytmusic_album":
        pair[0], pair[1] = pair[1], pair[0]


def _compare_finalists(client, state, judged, remaining, model, runs, audio=None):
    """Ask both orders together. Only a consistent majority can settle a close call."""
    finalists = judged[:2]
    if audio:
        verdict = audio(*finalists)
        if verdict == "match":
            _tie_result(finalists, "fingerprint_match")
            judged[:2] = finalists
            return None
        if verdict in {"different", "uncertain", "insufficient", "cancelled"}:
            reason = "different_performances" if verdict == "different" else "audio_unresolved"
            for row in finalists:
                row["_decision_comparison"] = {"votes": [], "result": reason}
            return reason
    if remaining < 2:
        return "comparison_budget"
    fields = (
        "title",
        "channel",
        "artists",
        "artist_roles",
        "album",
        "year",
        "duration",
        "language",
    )
    options = []
    for row in finalists:
        info = {k: row[k] for k in fields if row.get(k)}
        info["edition"] = row.get("_edition_tags", [])
        notes = row["_question_evidence"]["notes"]
        for key in ("artist", "release", "version"):
            if notes[key]:
                info[key + "_note"] = notes[key]
        options.append(str(info))
    prompts = {}
    for index, qid in enumerate((dq.choice_id(), "reversed_match::choice")):
        prompts[qid] = {
            "type": client.dialect.choice,
            "instructions": (
                "Compare A and B directly against the requested song and lead vocalist. "
                "Respect the requested guests, language and edition. Prefer evidence of the "
                "requested performance over a cover, new take or excerpt. Ignore order, "
                "popularity and upload date. If both fit but the performances cannot be "
                "distinguished, choose unknown."
            ),
            "criteria": {
                "A": options[index],
                "B": options[1 - index],
                "equivalent": "The same requested recording is explicitly documented for both",
                "neither": "Both contradict the request",
                "unknown": "Insufficient evidence",
            },
        }
    votes, scores = [], []
    for _ in range(runs):
        answers = _answers(client, state, prompts, model, runs)
        for index, (qid, prompt) in enumerate(prompts.items()):
            dist = _distribution(client, answers.get(qid), qid, prompt["criteria"])
            if index:
                dist["A"], dist["B"] = dist["B"], dist["A"]
            scores.append(dist)
            votes.append(next((k for k, p in dist.items() if p > 0.5), "unknown"))
    decision = votes[0] if len(set(votes)) == 1 else "inconsistent"
    for key, row in zip(("A", "B"), finalists, strict=True):
        row["_decision_choice_probability"] = mean(d[key] for d in scores)
        row["_decision_finalist"] = key
        row["_decision_comparison"] = {"votes": votes, "result": decision}
    if decision == "B":
        judged[0], judged[1] = judged[1], judged[0]
    if decision in ("A", "B", "equivalent"):
        return None
    # A single uncertain vote does not contradict the catalogue when both
    # listings document the same issue and every directional vote favours
    # the album track. Opposing votes or a "neither" are never resolved here.
    album_votes = {
        key
        for key, r in zip(("A", "B"), finalists, strict=True)
        if r.get("_source") == "ytmusic_album"
    }
    undecided = decision == "unknown" or (
        len(album_votes) == 1 and set(votes) == album_votes | {"unknown"}
    )
    if undecided and _same_listing(*finalists):
        _tie_result(finalists, "same_listing")
        judged[:2] = finalists
        return None
    return "finalists_" + decision


def _resolve_release_pair(audio, judged, threshold):
    """Clear only a mutual publication conflict, without overriding any other veto."""
    if not audio or len(judged) < 2:
        return
    from .matching import media_id
    from .finalist_audio import compatible

    pair = judged[:2]
    if any(r.get("_release_conflict") for r in judged[2:]):
        return
    if not compatible(*pair) or any(
        row["_decision_failed_gates"] != ["conflicting_releases"]
        or row["_decision_score"] < threshold
        or row.get("_conflict_with") != media_id(pair[1 - i])
        for i, row in enumerate(pair)
    ):
        return
    if audio(*pair) != "match":
        return
    for row in pair:
        row["_release_conflict"] = row["_edition_risk"] = False
        row["_decision_failed_gates"] = []
        row["_decision_approved"] = row["_decision_eligible"] = True
        row["_composite_score"] = round(row["_decision_score"] * 100)
    _tie_result(pair, "fingerprint_match")
    judged[:2] = pair


def select_recording(client, artist, song, candidates, reference, runs):
    metadata = {**(reference or {}), "artist": artist}
    audio = metadata.pop("_compare_audio", None)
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
        row = dict(row, _question_evidence=inspect_metadata(row, artist, song, metadata))
        prompts = questions_for(row, client.dialect, metadata)
        if len(questions) + len(prompts) > client.max_questions:
            skipped.append(dict(row, _review_reason="question_budget"))
            continue
        key = f"candidate_{len(kept)}"
        questions.update({dq.question_id(key, d): q for d, q in prompts.items()})
        kept.append((row, key, {"song": []}, tuple(prompts)))
    model = getattr(client, "model", None)
    if not kept:
        return None, client._unevaluated(skipped)
    for _ in range(runs):
        answers = _answers(client, state, questions, model, runs)
        for _, key, samples, kinds in kept:
            for kind in kinds:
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
    judged = [_judge(client, row, song, metadata, samples, runs) for row, _, samples, _ in kept]
    for row, (_, key, _, kinds) in zip(judged, kept, strict=True):
        row["_decision_prompts"] = {
            kind: questions[dq.question_id(key, kind)]["instructions"]["question"] for kind in kinds
        }
    judged.sort(
        key=lambda r: (
            r["_decision_approved"],
            r["_decision_eligible"],
            r["_decision_stable"],
            r["_decision_ranking_score"],
        ),
        reverse=True,
    )
    _resolve_release_pair(audio, judged, client.threshold)
    if (
        not audio
        and not judged[0]["_decision_approved"]
        and not any(row.get("_review_reason") == "question_budget" for row in skipped)
    ):
        resolve_catalogue(judged, metadata, song, client.threshold, "conflicting_releases")
    if (
        len(judged) > 1
        and judged[1]["_decision_approved"]
        and prefer_original(judged[1], judged[0])
    ):
        judged[0], judged[1] = judged[1], judged[0]
    reason = None
    if judged[0]["_decision_approved"] and any(
        other.get("_review_reason") == "question_budget"
        and other["_composite_score"] >= judged[0]["_heuristic_score"]
        and not same_recording(judged[0], other)
        and not prefer_original(judged[0], other)
        for other in skipped
    ):
        # A cheaper prompt must not win just because a stronger rival did not fit.
        reason = "comparison_budget"
    elif (
        len(judged) > 1
        and judged[1]["_decision_approved"]
        and not judged[0].get("_decision_comparison")
        and not same_recording(judged[0], judged[1])
        and not prefer_original(judged[0], judged[1])
        and abs(judged[0]["_decision_ranking_score"] - judged[1]["_decision_ranking_score"]) < 0.05
    ):
        reason = _compare_finalists(
            client, state, judged, client.max_questions - len(questions), model, runs, audio
        )
        if reason and resolve_catalogue(judged, metadata, song, client.threshold, reason):
            reason = None
    if reason:
        for row in judged:
            if row["_decision_approved"]:
                row["_decision_approved"] = row["_decision_eligible"] = False
                row["_decision_failed_gates"].append(reason)
                row["_composite_score"] = 0
    best = judged[0] if judged[0]["_decision_approved"] else None
    if best:
        best["_decision_selected"] = True
    return best, [
        (r, r["_composite_score"], r["_score_breakdown"]) for r in judged
    ] + client._unevaluated(skipped)
