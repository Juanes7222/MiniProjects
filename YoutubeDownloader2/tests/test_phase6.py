"""Regression tests for refinement, recording evidence and offline review."""

import json
import sys
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from tools.compare_selection import compare

from ytdl_core.active_review import expected_gain, prioritize
from ytdl_core.adaptive import plan_queries, trace_selection
from ytdl_core.cli import main
from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.dry_run import preview_search
from ytdl_core.cli.tui_detail import details
from ytdl_core.cli.tui_session import library
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.editions import edition_conflict
from ytdl_core.library_audit import audit_entries, audit_report
from ytdl_core.matching import norm, rule_key
from ytdl_core.result import DownloadResult
from ytdl_core.search import _dedup_results, search_all_sources, select_best_result
from ytdl_core.state import state_detail

ARTIST = "Marcos Witt"
SONG = "De Gloria en Gloria"


def video(**changes):
    row = dict(
        title=SONG,
        id="E_ryat31qT8",
        channel="Marcos Witt Oficial",
        artists=[ARTIST],
        duration=235,
        _source="youtube",
    )
    row.update(changes)
    return row


def select(*rows):
    return select_best_result(list(rows), ARTIST, SONG, None, Config(), None, None)


def test_retry_translation_finds_main_title_without_duplicates():
    calls = []
    trace = {}

    def search(a, s, source, opts, queries):
        calls.append(queries)
        row = (
            video(id="0O2XfbxNIPc", title="De Glória em Glória (De Gloria en Gloria)")
            if len(calls) == 1
            else video()
        )
        return [dict(row, _hits=[dict(source=source, query=queries[0], rank=1)])]

    with (
        patch("ytdl_core.search.search_ytmusic_official", return_value=[]),
        patch("ytdl_core.search.search_with_variants", side_effect=search),
    ):
        rows = search_all_sources(ARTIST, SONG, ["youtube"], {"search_trace": trace}, cache=False)
    assert len(calls) == 2 and 1 <= len(calls[1]) <= 2
    assert trace["trigger"] == "posible traducción" and trace["added"] == 1
    assert not set(map(norm, calls[0])) & set(map(norm, calls[1]))
    best, ranked = select(*rows)
    trace.update(trace_selection(ranked, best, 25))
    assert trace["selected"] == "E_ryat31qT8"
    assert trace["excluded"] == {"alias_only": 1}
    result = DownloadResult(ARTIST, SONG, selection_trace=trace)
    assert state_detail(result)["selection_trace"] == trace


@pytest.mark.parametrize(
    "reason,fragment",
    [
        ("guest_only", "Topic"),
        ("unrequested_cover", "original audio"),
        ("unconfirmed_album", "álbum original"),
        ("language_conflict", "español"),
    ],
)
def test_queries_follow_rejection(reason, fragment):
    ranked = [(video(_review_reason=reason), -9999, {})]
    plan = plan_queries(ARTIST, SONG, ranked, 25, "", {"language": "es"}, [])
    assert fragment in plan["queries"][0]
    assert "selected" not in trace_selection(ranked, None, 25)


def test_strong_catalog_and_user_choices_stop_expansion():
    _, ranked = select(video(album="Colección"))
    assert not plan_queries(ARTIST, SONG, ranked, 25, "", {}, [])
    assert not plan_queries(ARTIST, SONG, [], 25, "", {"youtube_id": "E_ryat31qT8"}, [])
    assert not plan_queries(ARTIST, SONG, [(video(_confirmed=True), 500, {})], 25, "", {}, [])


def test_conflicting_credits_for_same_id_never_count_as_consensus():
    a = video(_source="ytmusic_api")
    b = video(_source="ytmusic_album", artists=["Otra persona"])
    for rows in [[a, b], [b, a]]:
        merged = _dedup_results(rows)
        assert len(merged) == 1
        assert edition_conflict(merged[0], SONG, {}) == "conflicting_credits"
        assert select(*merged)[0] is None


def test_different_album_requires_same_recording():
    row = video(album="Otra edición", _reference_album="Primera edición")
    assert select(dict(row))[0] is None
    assert select(dict(row, recording_id="wrong", _reference_recording="original"))[0] is None
    best, _ = select(dict(row, recording_id="original", _reference_recording="original"))
    assert best and not best.get("_required_recording")
    best, _ = select(dict(row, _reference_recording="original"))
    assert best["_required_recording"] == "original" and best["_fp_risk"]
    assert not MusicDownloader._matches_recording(best, "other")
    assert MusicDownloader._matches_recording(best, "original")


@pytest.mark.parametrize(
    "suffix,code",
    [
        ("Regrabación", "rerecorded"),
        ("Remix", "remix"),
        ("Radio Edit", "excerpt"),
        ("Popurrí", "medley"),
        ("Cover", "cover"),
        ("Karaoke", "backing"),
    ],
)
def test_unrequested_version_only(suffix, code):
    title = f"{SONG} ({suffix})"
    assert edition_conflict(video(title=title), SONG, {}) == "unrequested_" + code
    assert edition_conflict(video(title=title), title, {}) is None


def test_remaster_is_penalized():
    best, ranked = select(
        video(id="remastered", album="Colección Remasterizada"), video(album="Colección")
    )
    assert "alternate_master" in ranked[-1][2]
    assert best["id"] == "E_ryat31qT8"


def test_preview_distinguishes_live_conflict_from_selection():
    args = SimpleNamespace(
        min_duration=60, max_duration=1080, proxy=None, sources=["youtube"], max_results=5
    )
    trace = {}
    rows = [video(album="Colección"), video(album="Colección en Vivo", id="concert")]
    with patch("ytdl_core.cli.dry_run.search_all_sources", return_value=rows):
        first, ranked, _ = preview_search(ARTIST, SONG, args, Config(), trace)
    assert all(row["_release_conflict"] for row, _, _ in ranked)
    assert trace["proposed"] == first["id"] and "selected" not in trace
    data = dict(
        status="preview",
        selection_trace=trace,
        decision_needs_review=True,
        matched_title=SONG,
        final_candidate_id=first["id"],
    )
    text = details((ARTIST, SONG), data, [], 0, [], "cyan").plain
    assert "ID propuesto" in text and "ID elegido" not in text and "Revisar" in text


def test_audit_tui_and_cli_leave_files_intact(tmp_path, monkeypatch):
    cfg = Config()
    path = tmp_path / "audio.mp3"
    path.write_bytes(b"unchanged")
    key = "Artista::Alza Tu Voz"
    entry = dict(
        file_path=str(path),
        source_title="Alza Tus Ojos",
        fingerprint_verified=True,
        final_candidate_id="same",
        status="downloaded",
        md5="1" * 32,
    )
    state = {
        "downloads": {
            key: entry,
            "Artista::Otro": dict(entry, human_verified=True, reviewed_media="youtube:old"),
        }
    }
    original = deepcopy(state)
    state_path = tmp_path / cfg.STATE_FILE
    raw = json.dumps(state).encode()
    state_path.write_bytes(raw)
    findings = audit_entries(state, {})
    assert {"weak_title", "duplicate_media", "duplicate_audio"} <= set(findings[key]["codes"])
    assert "changed_id" in findings["Artista::Otro"]["codes"]
    assert state == original
    args = parse_args(
        ["--file", "song.json", "--tui", "--review", "--active-review", "--output", str(tmp_path)]
    )
    _, pending = library(args, cfg, {})
    assert pending["Artista", "Alza Tu Voz"]["audit"]["related"] == ["Artista::Otro"]
    monkeypatch.setattr(sys, "argv", ["ytdl", "--audit-library", "--output", str(tmp_path)])
    main()
    report = json.loads((tmp_path / "selection_audit.json").read_text(encoding="utf8"))
    assert report["inspected"] == report["flagged"] == 2
    assert state_path.read_bytes() == raw and path.read_bytes() == b"unchanged"


def test_manual_authority_and_conflicts():
    key = ARTIST + "::" + SONG
    entry = dict(
        status="downloaded", source_title="Otra", final_candidate_id="same", human_verified=True
    )
    state = {"downloads": {key: entry}}
    assert not audit_report(state, {})["flagged"]
    rules = {rule_key(ARTIST, SONG): {"youtube_id": "new", "reject": ["youtube:same"]}}
    assert set(audit_entries(state, rules)[key]["codes"]) == {"pinned_mismatch", "user_rejected"}
    entry.update(
        human_verified=False,
        audio_evidence={"reason": "different"},
        decision_failed_gates=["cover"],
    )
    assert {"audio_conflict", "model_veto"} <= set(audit_entries(state, {})[key]["codes"])


def test_learning_gain_falls_as_feedback_accumulates():
    assert expected_gain(0, 0) == pytest.approx(1 / 36)
    assert expected_gain(0, 0) > expected_gain(1, 1) > expected_gain(2, 0)
    candidates = [
        dict(path=True, entry={"channel_id": "C"}, artist=ARTIST, song=s, key=s) for s in ["A", "B"]
    ]
    first = prioritize(candidates, {})
    assert first[0]["channel_gain"] == 1
    rules = {
        rule_key(ARTIST, "Otra"): dict(accept=["youtube:x"], feedback_channels={"youtube:x": "C"})
    }
    assert prioritize(candidates, rules)[0]["channel_gain"] < 1
    result = DownloadResult(ARTIST, SONG, selection_trace={"competition": {"disagreement": True}})
    assert MusicDownloader._needs_review(None, result)


def test_compare_requires_same_manifest_and_preserves_unknowns():
    row = dict(
        artist=ARTIST,
        song=SONG,
        selected=None,
        pool=1,
        eligible=0,
        reverse=False,
        expected=None,
        label="capture",
    )
    report = dict(provider="heuristic", manifest_sha256="frozen", results=[row])
    summary = compare([report])["runs"][0]
    assert summary["captures_for_review"] == 1 and summary["correct"] == 0
    assert summary["captures_labelled"] == 0
    with pytest.raises(ValueError, match="manifest"):
        compare([report, dict(report, manifest_sha256="other")])
    with pytest.raises(ValueError, match="requests"):
        compare([report, dict(report, results=[dict(row, expected=[])])])
