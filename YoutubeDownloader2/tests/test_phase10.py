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


def test_duration_rounding_can_break_a_catalogue_tie_without_claiming_audio_match():
    for rows in (pair(duration=242), list(reversed(pair(duration=242)))):
        best, ranked = select(rows, votes=("unknown", "equivalent"))
        assert best["id"] == "aaaaaaaaaaa"
        assert best["_decision_comparison"] == {
            "result": "catalogue_duration",
            "abstention": "finalists_inconsistent",
            "votes": ["unknown", "equivalent"],
        }
        assert best["_fp_risk"] and not best.get("_confirmed")
        assert "catálogo" in trace_selection(ranked, best, 25)["basis"]


def test_catalogue_prefers_album_before_collection_and_preserves_other_gates():
    best, ranked = select(pair(album="Grandes éxitos"))
    assert best["id"] == "aaaaaaaaaaa"
    assert best["_decision_comparison"]["result"] == "album_before_collection"
    assert ranked[1][0]["_decision_failed_gates"] == ["conflicting_releases"]
    assert select(pair(album="Grandes éxitos"), performer="other")[0] is None
    assert select(pair(album="Grandes éxitos"), audio=lambda *_: "different")[0] is None


def test_credit_distribution_requires_more_support_than_all_contrary_roles():
    from ytdl_core.catalogue_choice import _safe

    best, _ = select(pair(duration=242))
    dims = {
        "song": 0.93,
        "artist.requested": 0.41,
        "artist.shared": 0.02,
        "artist.unknown": 0.25,
        "artist.other": 0.15,
        "artist.author": 0.17,
    }
    best["_decision_dimensions"] = dims
    assert _safe(best, 0.6)
    assert not _safe(dict(best, artist_ids=[]), 0.6)
    assert not _safe(dict(best, album="Venceu (Ao Vivo)"), 0.6)
    dims.update({"artist.other": 0.29, "artist.unknown": 0.11})
    assert not _safe(best, 0.6)


@pytest.mark.parametrize(
    "changes",
    [
        {"duration": 250},
        {"artist_ids": ["unrelated"]},
        {"language": "pt"},
        {"album_id": "second"},
        {"recording_id": "second"},
    ],
)
def test_catalogue_tie_keeps_incompatible_identifiers_and_duration_blocked(changes):
    rows = pair(**changes)
    for row in rows:
        if row["id"] == "aaaaaaaaaaa":
            row.update(language="es", album_id="first", recording_id="first")
    assert select(rows)[0] is None


def test_local_audit_requires_independent_confirmation_and_exact_release(tmp_path):
    from ytdl_core.catalogue_choice import load_references

    path = tmp_path / "catalogue.csv"
    header = "Resultado;Acción;Enlace;Otro enlace;Artista solicitado;Canción solicitada;Crédito encontrado;Título encontrado;Álbum\n"
    row = "Confirmada;Conservar;https://www.youtube.com/watch?v=aaaaaaaaaaa;https://music.apple.com/us/album/example;Grupo Horizonte;Caminos de Luz;Grupo Horizonte;Caminos de Luz;El Viaje\n"
    path.write_text(header + row, encoding="utf8")
    config = Config(CATALOGUE_REFERENCES=load_references(path))
    case = question_controls()[0]
    original = dict(case["pool"][0], id="aaaaaaaaaaa")
    rival = dict(original, id="bbbbbbbbbbb", album="Otro álbum")

    def choose(first):
        rows = rank_results([first, rival], case["artist"], case["song"], None, config)
        return select([r for r, _, _ in rows])[0]

    assert choose(original)["_decision_comparison"]["result"] == "corroborated_release"
    assert choose(dict(original, album="Otro disco")) is None
    assert choose(dict(original, id="ccccccccccc")) is None
    for change in (
        row.replace("music.apple.com", "other.example"),
        row.replace("Confirmada", "Indicio"),
        row.replace("Grupo Horizonte", "Otro", 1),
        row + row.replace("aaaaaaaaaaa", "bbbbbbbbbbb"),
    ):
        path.write_text(header + change, encoding="utf8")
        assert not load_references(path)


def test_missing_track_from_audit_still_passes_through_all_filters(monkeypatch):
    from ytdl_core.matching import rule_key
    from ytdl_core.search import _recover_audited_track

    case = question_controls()[0]
    artist, song = case["artist"], case["song"]
    config = Config(CATALOGUE_REFERENCES={rule_key(artist, song): ("aaaaaaaaaaa", "el viaje")})
    other = dict(case["pool"][0], id="aaaaaaaaaaa", artists=["Otra Voz"])
    lookup = Mock(return_value=other)
    monkeypatch.setattr("ytdl_core.search._lookup_video", lookup)
    trace = {}

    def recover(rows, **rule):
        return _recover_audited_track(
            rows, artist, song, config, {"search_trace": trace}, rule, 25, False
        )

    assert recover([], reject=["youtube:aaaaaaaaaaa"]) == []
    assert recover([], youtube_id="bbbbbbbbbbb") == []
    assert recover([], album="Otro disco") == []
    assert recover([case["pool"][0]]) == [case["pool"][0]]
    lookup.assert_not_called()
    results = recover([])
    assert trace["catalogue_lookup"] == "aaaaaaaaaaa"
    assert rank_results(results, artist, song, None, config)[0][1] < 0
    lookup.side_effect = OSError("Unavailable")
    assert recover([]) == []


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
    from ytdl_core.cli.inputs import songs_from_json
    from ytdl_core.matching import norm

    root = Path(__file__).resolve().parents[1]
    audit = root / "auditoria_song"
    new = json.loads(load_gz(audit / "fase10/nuevas.json.gz"))
    old = historical(audit)
    source = songs_from_json(root / "song.json")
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
