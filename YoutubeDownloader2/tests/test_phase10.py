"""Test local tie resolution without models, network, or media files."""

from __future__ import annotations

import json
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

import pytest

from tools.benchmark_recordings import question_controls
from ytdl_core.adaptive import trace_selection
from ytdl_core.config import Config
from ytdl_core.finalist_audio import compatible, sample_pair, strong_match
from ytdl_core.kev import KevClassifier
from ytdl_core.scorer import rank_results


def pair(**changes):
    case = question_controls()[0]
    row = dict(case["pool"][0], id="aaaaaaaaaaa", _source="ytmusic_album")
    other = dict(row, id="bbbbbbbbbbb", _source="ytmusic_api", channel="Grupo Horizonte - Topic")
    other.update(changes)
    return [
        r for r, _, _ in rank_results([row, other], case["artist"], case["song"], None, Config())
    ]


def select(rows, audio=None, votes=("unknown", "unknown"), performer="requested"):
    client = KevClassifier(threshold=0.35)
    case = question_controls()[0]

    def answer(state, questions, model):
        assert "_compare_audio" not in json.dumps(state)
        output = {}
        for key, q in questions.items():
            kind = key.split("::")[-1]
            if kind == "song":
                output[key] = {"noul": 0.99}
                continue
            selected = {
                "artist": performer,
                "choice": votes[int(key.startswith("reversed_match"))],
            }.get(kind, "unknown")
            output[key] = {
                "probabilities": {name: float(name == selected) for name in q["criteria"]}
            }
        return output

    try:
        with patch.object(client, "_evaluate", side_effect=answer):
            return client.select(case["artist"], case["song"], rows, {"_compare_audio": audio})
    finally:
        client.close()


def test_explicit_catalogue_support_can_resolve_missing_evidence():
    best, ranked = select(pair())
    assert best["id"] == "aaaaaaaaaaa"
    assert best["_decision_comparison"]["result"] == "same_listing"
    assert "catálogo" in trace_selection(ranked, best, 25)["basis"]
    album_vote = best["_decision_finalist"]
    other_vote = "B" if album_vote == "A" else "A"
    assert select(pair(), votes=(album_vote, "unknown"))[0]["id"] == "aaaaaaaaaaa"
    assert select(pair(), votes=(other_vote, "unknown"))[0] is None


@pytest.mark.parametrize(
    "votes", [("A", "A"), ("B", "B"), ("neither", "neither"), ("A", "neither")]
)
def test_never_overrule_conflicting_or_negative_votes(votes):
    assert select(pair(), votes=votes)[0] is None


@pytest.mark.parametrize(
    "change",
    [
        {"duration": 241},
        {"artist_ids": ["other"]},
        {"artists": []},
        {"album": "Otro álbum"},
        {"title": "Caminos de Luz (En Vivo)"},
    ],
)
def test_partial_catalogue_metadata_is_not_equivalence(change):
    from ytdl_core.recording import _same_listing

    rows = [dict(r, _decision_approved=True) for r in pair(**change)]
    assert not _same_listing(*rows)


def test_match_resolves_mutual_release_conflict_only():
    audio = Mock(return_value="match")
    assert select(pair(album="Otro álbum"))[0] is None
    best, ranked = select(pair(album="Otro álbum"), audio)
    audio.assert_called_once()
    assert best and best["_decision_comparison"]["result"] == "fingerprint_match"
    assert all(not row["_release_conflict"] for row, _, _ in ranked)
    audio.reset_mock()
    assert select(pair(album="Otro álbum"), audio, performer="other")[0] is None
    audio.assert_not_called()


@pytest.mark.parametrize("verdict", ["different", "uncertain", "insufficient", "cancelled"])
def test_nonmatching_clips_do_not_auto_select(verdict):
    best, ranked = select(pair(), Mock(return_value=verdict))
    assert best is None and all(not r["_decision_approved"] for r, _, _ in ranked)


def test_audio_cannot_cancel_other_constraints():
    a, b = pair()
    assert compatible(a, b)
    for key in (
        "_language_required",
        "_role_risk",
        "_required_recording",
        "_review_reason",
        "_confirmed",
    ):
        assert not compatible(dict(a, **{key: True}), b)
    assert not compatible(dict(a, recording_id="one"), dict(b, recording_id="two"))
    assert not compatible(a, dict(b, duration=a["duration"] + 45))


def test_short_or_partial_matches_do_not_identify_a_performance():
    report = dict(
        verdict="match", windows=[0.02] * 6, matching=6, overlap_seconds=75, coverage=0.98
    )
    assert strong_match(report)
    for change in (
        dict(overlap_seconds=27),
        dict(windows=[None] + [0.02] * 5),
        dict(windows=[0.02] * 5 + [0.22]),
        dict(coverage=0.65),
        dict(matching=3),
    ):
        assert not strong_match(dict(report, **change))


def test_pair_uses_temporary_files_and_valid_ids_even_after_failure():
    paths = []

    def read(url, folder):
        assert url.startswith("https://www.youtube.com/watch?v=")
        path = folder / f"{len(paths)}.mp3"
        paths.append(path)
        path.write_bytes(b"test")
        return path

    with patch("ytdl_core.fingerprint.find_fpcalc", return_value="fpcalc"):
        a, b = pair()
        assert sample_pair([dict(a, id="../bad"), b], read, Event())["verdict"] == "unavailable"
        stop = Event()
        stop.set()
        assert sample_pair([a, b], read, stop)["verdict"] == "cancelled"
        assert paths == []
        with patch("ytdl_core.finalist_audio.compare_files", side_effect=ValueError("bad")):
            with pytest.raises(ValueError):
                sample_pair([a, b], read, Event())
    assert len(paths) == 2 and not any(p.exists() for p in paths)


def test_new_set_is_disjoint_and_not_seeded_with_answers():
    from tools.phase10_results import historical, load_gz
    from ytdl_core.matching import norm

    root = Path(__file__).resolve().parents[1]
    audit = root / "auditoria_song"
    new = json.loads(load_gz(audit / "fase10/nuevas.json.gz"))
    old = historical(audit)
    source = json.loads((root / "song.json").read_text(encoding="utf-8-sig"))
    previous_titles = {norm(t) for songs in source.values() for t in songs}
    previous_ids = {r["id"] for c in old for r in c["pool"]}
    assert not previous_titles.intersection(norm(c["song"]) for c in new)
    assert not previous_ids.intersection(c["expected"][0] for c in new)
    assert len(new) == len({c["expected"][0] for c in new}) == 59
    for c in new:
        assert not c.get("rule") and not c.get("reference")
        assert not any(h["source"] == "discography" for t in c["pool"] for h in t.get("_hits", []))


def test_download_tie_audio_is_opt_in_and_traced(tmp_path, spy_events):
    from threading import Lock
    from ytdl_core.core import MusicDownloader
    from ytdl_core.result import DownloadResult

    case = question_controls()[0]
    artist, song = case["artist"], case["song"]
    for enabled in (False, True):
        cfg = Config(COMPARE_FINALISTS=enabled)
        classifier = Mock()
        downloader = MusicDownloader(config=cfg, events=spy_events, kev_classifier=classifier)
        result = DownloadResult(artist, song)

        def choose(a, s, candidates, reference_metadata, runs):
            callback = (reference_metadata or {}).get("_compare_audio")
            assert bool(callback) == enabled
            if callback:
                assert callback(*candidates) == "match"
            return candidates[0], [
                (r, r["_composite_score"], r["_score_breakdown"]) for r in candidates
            ]

        classifier.select.side_effect = choose
        evidence = dict(
            verdict="match", windows=[0.02] * 7, matching=7, overlap_seconds=82, coverage=1
        )
        with (
            patch("ytdl_core.core.search_all_sources", return_value=pair()),
            patch("ytdl_core.finalist_audio.sample_pair", return_value=evidence) as samples,
        ):
            downloader._search_and_select(
                artist, song, tmp_path, {}, Lock(), "key", result, Event(), None
            )
        assert samples.call_count == int(enabled)
        assert ("finalist_audio" in result.selection_trace) == enabled
