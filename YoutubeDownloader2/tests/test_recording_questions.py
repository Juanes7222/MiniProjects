"""Evidence routing, abstention and position-independent comparison in contract v7."""

from unittest.mock import patch

import pytest

from tools.benchmark_recordings import question_controls
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.jev import JevClassifier, JevEvaluationError
from ytdl_core.scorer import rank_results

CASES = {c["label"]: c for c in question_controls()}


def pool(key="lead", reference=240):
    c = CASES[key]
    return [r for r, _, _ in rank_results(c["pool"], c["artist"], c["song"], reference, Config())]


def run(rows, answers, *, budget=32, runs=1):
    client = JevClassifier(threshold=0.35, max_questions=budget)
    case = CASES["lead"]
    with patch.object(client, "_evaluate", side_effect=answers) as model:
        best, ranked = client.select(case["artist"], case["song"], rows, runs=runs)
    return best, ranked, model


def responses(state, questions, model, **overrides):
    values = {}
    for qid, question in questions.items():
        kind = qid.split("::")[-1]
        if kind == "song":
            values[qid] = {"noul": overrides.get("song", 0.99)}
            continue
        choice = overrides.get(
            qid, overrides.get(kind, "requested" if kind == "artist" else "unknown")
        )
        values[qid] = {"probabilities": {k: float(k == choice) for k in question["criteria"]}}
    return values


@pytest.mark.parametrize(
    "case,extra",
    [
        ("lead", set()),
        ("late_credit", set()),
        ("short_unknown", {"length"}),
        ("excerpt", {"length"}),
        ("live_remix", {"release"}),
        ("remaster", {"release"}),
        ("live_backing", {"version"}),
        ("translated", {"language"}),
        ("mixed", {"language"}),
    ],
)
def test_question_routing(case, extra):
    _, ranked, model = run(pool(case), responses)
    assert model.call_count == 1
    assert set(ranked[0][0]["_decision_questions"]) == {"song", "artist"} | extra
    assert ranked[0][0]["_decision_contract"] == 7


def test_credits_outside_the_first_paragraph_are_retained():
    best, ranked, model = run(pool("late_credit"), responses)
    prompts = model.call_args.args[1]
    note = prompts["candidate_0::artist"]["instructions"]["candidate"]["credit_note"]
    assert "Lead vocals: Ana Sol" in note and "Gracias" not in note
    assert (
        len(note) <= 360
        and "channel" not in prompts["candidate_0::song"]["instructions"]["candidate"]
    )
    assert best is None
    assert "conflicting_lead" in ranked[0][0]["_decision_failed_gates"]


def test_duration_needs_a_reference():
    best, _, _ = run(pool("short_unknown", reference=None), responses)
    assert best and "length" not in best["_decision_questions"]
    best, ranked, model = run(pool("short_unknown"), responses)
    assert best is None and "shorter_than_reference" in ranked[0][0]["_decision_failed_gates"]
    details = model.call_args.args[1]["candidate_0::length"]["instructions"]["candidate"]
    assert details["reference_seconds"] == 240 and details["duration_seconds"] == 148


@pytest.mark.parametrize(
    "case,kind,allow,deny",
    [
        ("translated", "language", "alias", "translated"),
        ("live_remix", "release", "original", "remix"),
        ("live_backing", "version", "standard", "backing"),
        ("remaster", "release", "remaster", "rerecorded"),
    ],
)
def test_decisions_follow_the_independent_answer(case, kind, allow, deny):
    for value, expected in ((allow, True), (deny, False)):
        best, _, _ = run(pool(case), lambda *a: responses(*a, **{kind: value}))
        assert bool(best) == expected


def test_ambiguous_answer_is_not_an_acquittal():
    for case in ("translated", "live_remix"):
        assert run(pool(case), responses)[0] is None
    assert run(pool("alias"), responses)[0]


def tied():
    row = pool()[0]
    return [row, dict(row, id="second", duration=238)]


@pytest.mark.parametrize(
    "forward,reverse,expected",
    [
        ("A", "B", "track"),
        ("B", "A", "second"),
        ("A", "A", None),
        ("B", "B", None),
        ("neither", "neither", None),
        ("unknown", "unknown", None),
        ("equivalent", "equivalent", "track"),
    ],
)
def test_finalists_require_consensus_in_both_orders(forward, reverse, expected):
    def reply(*args):
        return responses(
            *args, **{"best_match::choice": forward, "reversed_match::choice": reverse}
        )

    best, ranked, model = run(tied(), reply)
    assert (best and best["id"]) == expected
    assert model.call_count == 2
    pair = model.call_args.args[1]
    assert (
        pair["best_match::choice"]["criteria"]["A"]
        == pair["reversed_match::choice"]["criteria"]["B"]
    )
    if not expected:
        assert all(not r["_decision_eligible"] for r, _, _ in ranked)


@pytest.mark.parametrize("budget", [2, 5])
def test_no_silent_winner_when_the_budget_does_not_cover_a_tie(budget):
    best, ranked, model = run(tied(), responses, budget=budget)
    assert best is None and model.call_count == 1
    assert "comparison_budget" in ranked[0][0]["_decision_failed_gates"]


def test_unstable_votes_are_not_accepted_by_averaging():
    votes = iter([0.99, 0.51])
    best, ranked, _ = run(pool(), lambda *a: responses(*a, song=next(votes)), runs=2)
    assert best is None and "unstable_answers" in ranked[0][0]["_decision_failed_gates"]


def test_failure_cannot_rescue_unresolved_credits(tmp_path, spy_events):
    c = CASES["late_credit"]
    client = JevClassifier()
    dl = MusicDownloader(events=spy_events, kev_classifier=client, musicbrainz=False)
    with (
        patch("ytdl_core.core.search_all_sources", return_value=c["pool"]),
        patch.object(client, "_evaluate", side_effect=JevEvaluationError("offline")),
        patch("ytdl_core.core.execute_download") as download,
    ):
        result = dl.download(c["artist"], c["song"], tmp_path)
        assert result.status == "failed"
        download.assert_not_called()
