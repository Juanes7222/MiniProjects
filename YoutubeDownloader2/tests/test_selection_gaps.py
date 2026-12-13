"""Regression coverage for edition identity, acoustic conflicts, feedback and RRF."""

import json
from itertools import permutations
from unittest.mock import patch

import pytest

from tools.audit_selection_gaps import ARTIST, SONG, candidate, catalog_sample, simulate
from ytdl_core.channels import ChannelTrust
from ytdl_core.cli.review import _build_candidates, save_feedback
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.fingerprint import _score_matches
from ytdl_core.matching import load_rules, norm, rule_key, title_weights
from ytdl_core.result import DownloadResult
from ytdl_core.scorer import rank_results
from ytdl_core.search import _dedup_results, fuse_queries, select_best_result


def test_edition_order_and_explicit_reference():
    releases = catalog_sample()[:4]
    cfg = Config(SELECTION_RULES={rule_key(ARTIST, SONG): {"album": releases[0]["album"]}})
    for order in permutations(releases):
        assert simulate(list(order))["selected"] is None
        assert select_best_result(list(order), ARTIST, SONG, None, Config(), None, None)[0] is None
        assert (
            select_best_result(list(order), ARTIST, SONG, None, cfg, None, None)[0]["id"]
            == releases[0]["id"]
        )


def test_unicode_and_edition_questions():
    assert norm("¡Aviva el Fuego!") == "aviva el fuego"
    assert "主" in norm(catalog_sample()[1]["title"])
    for name in ("version", "language"):
        assert any(q.endswith("::" + name) for q in simulate(catalog_sample())["questions"][0])
    assert simulate([candidate("x")], title_answer=0.25)["selected"] is None


def test_secondary_credit_and_collaborations():
    secondary = candidate("x", artists=["A", ARTIST], artist_ids=["a", "b"])
    assert simulate([secondary], artist_answer="unknown")["selected"] is None
    assert (
        simulate([dict(secondary, artist_roles=["lead", "co-lead"])], artist_answer="shared")[
            "selected"
        ]
        == "x"
    )
    assert simulate([dict(secondary, artist_roles=["lead", "composer"])])["selected"] is None
    wanted = SONG + " (feat. Invitado)"
    for suffix in ("", " (feat. Otro)", " (feat. Invitado)"):
        row = candidate("a", title=SONG + suffix)
        ranked = rank_results([row], ARTIST, wanted, None, Config())
        assert (ranked[0][1] > 0) == ("Invitado" in suffix)


def test_missing_or_different_recording_and_artist_ids():
    rule = {"artist_id": "example-main", "recording_id": "wanted"}
    cfg = Config(SELECTION_RULES={rule_key(ARTIST, SONG): rule})
    pool = [
        candidate("a", recording_id="other"),
        candidate("b", artist_ids=["wrong"]),
        candidate("c"),
        candidate("d", recording_id="wanted"),
    ]
    rows = {r["id"]: r for r, _, _ in rank_results(pool, ARTIST, SONG, None, cfg)}
    assert rows["a"]["_review_reason"] == "different_recording"
    assert rows["b"]["_review_reason"] == "different_artist_id"
    assert rows["c"]["_required_recording"] == "wanted"
    assert not MusicDownloader._matches_recording(rows["c"], None)
    assert MusicDownloader._matches_recording(rows["d"], "wanted")
    assert not MusicDownloader._matches_recording({"_reference_recording": "x"}, "y")


@pytest.mark.parametrize("kind", ["Pista", "Remix", "Karaoke", "Instrumental", "Medley"])
def test_fingerprint_version(kind):
    version = SONG + f" ({kind})"
    hits = [(0.98, "r", version, ARTIST)]
    assert not _score_matches(hits, ARTIST, SONG, Config(), None)[0]
    assert _score_matches(hits, ARTIST, version, Config(), None)[0]


def test_stronger_conflicting_fingerprint_in_either_order():
    hits = [(0.99, "different", "Another", "Other"), (0.85, "r", SONG, ARTIST)]
    for order in permutations(hits):
        ids = []
        assert _score_matches(order, ARTIST, SONG, Config(), None, ids.append)[:2] == (False, 0.99)
        assert not ids


def test_fingerprint_id_without_cache(tmp_path):
    dl = MusicDownloader(acoustid_key="test", force_fingerprint=True)
    result = DownloadResult(ARTIST, SONG)
    with (
        patch.object(dl._fingerprint_cache, "get", return_value=None),
        patch.object(dl._fingerprint_cache, "coalesce", return_value=False),
        patch.object(dl, "_fingerprint_one", return_value=(True, 0.98, SONG, "ok", "rec")),
    ):
        assert dl._fingerprint_check(ARTIST, SONG, "url", tmp_path, {}, [], result)[0]
        assert result.recording_id == "rec"
        assert not dl._fingerprint_check(
            ARTIST, SONG, "url", tmp_path, {"_required_recording": "other"}, [], result
        )[0]
        assert not result.recording_id


@pytest.mark.parametrize("k", [10, 30, 60])
def test_global_fusion(k):
    rows = [
        fuse_queries([q], [[candidate("a")]], "youtube", 10, k)[0]
        for q in ("Canción", '"cancion"', "otra consulta")
    ]
    result = _dedup_results(rows, k)[0]
    assert result["_rrf"] == pytest.approx(2 / (k + 1))
    assert len(result["_hits"]) == 3
    assert (
        title_weights(rows, ARTIST, ["Mi canción", "Mi voz"])["mi"]
        < title_weights(rows, ARTIST, ["Mi canción", "Mi voz"])["voz"]
    )


def test_feedback_survives_replacement_and_can_be_reversed(tmp_path):
    cfg = Config(
        SELECTION_RULES_PATH=str(tmp_path / "rules.json"),
        DECISION_CALIBRATION_LOG=str(tmp_path / "log.jsonl"),
    )
    cand = dict(
        artist=ARTIST,
        song=SONG,
        key=f"{ARTIST}::{SONG}",
        entry=dict(id="id", channel_id="UC1", decision_id="test"),
    )
    for accepted in (False, False, True):
        save_feedback(cfg, cand, accepted)
        cfg.SELECTION_RULES = load_rules(tmp_path / "rules.json")
        trust = ChannelTrust.from_state({"downloads": {}}, cfg)
        bonus = trust.recording_bonus({"channel_id": "UC1"}, ARTIST)
        assert bonus > 0 if accepted else bonus < 0
    events = [
        json.loads(line)
        for line in (tmp_path / "log.jsonl").read_text(encoding="utf8").splitlines()
    ]
    assert events[-1]["accepted"] and events[-1]["decision_id"] == "test"


def test_queue_includes_missing_download_and_conflict(tmp_path):
    path = tmp_path / "song.mp3"
    path.touch()
    state = {
        "downloads": {
            "A::B": {"decision_needs_review": True},
            "A::C": {
                "decision_needs_review": True,
                "fingerprint_verified": True,
                "file_path": str(path),
            },
            "A::D": {"human_verified": True, "file_path": str(path)},
        }
    }
    queue = _build_candidates(state, tmp_path, "mp3", {}, True)
    assert [r["path"] for r in queue] == [None, path]


def test_recorded_rounds_reproduce_catalog_and_search_votes():
    from tools.replay_selection import frozen_pool
    from ytdl_core import search

    rounds, catalog = [], []
    with (
        patch.object(search, "search_source", return_value=[candidate("s")]),
        patch.object(search, "search_ytmusic_official", return_value=[candidate("music")]),
    ):
        pool = search.search_all_sources(
            ARTIST,
            SONG,
            ["youtube"],
            {
                "capture_rounds": rounds,
                "capture_catalog": catalog,
            },
            cache=False,
        )
    assert rounds and catalog
    replay = frozen_pool({"rounds": rounds, "catalog": catalog}, 30)
    assert {r["id"]: r["_rrf"] for r in replay} == {r["id"]: r["_rrf"] for r in pool}


def test_selector_refuses_conflict_without_audio_and_records_outcome(tmp_path, spy_events):
    cfg = Config(DECISION_CALIBRATION_LOG=str(tmp_path / "events.jsonl"))
    dl = MusicDownloader(config=cfg, events=spy_events, skip_fingerprint=True, musicbrainz=False)
    with (
        patch("ytdl_core.core.search_all_sources", return_value=catalog_sample()),
        patch("ytdl_core.core.execute_download") as download,
    ):
        result = dl.download(ARTIST, SONG, tmp_path)
        assert result.decision_needs_review
        download.assert_not_called()
    events = [
        json.loads(line)
        for line in (tmp_path / "events.jsonl").read_text(encoding="utf8").splitlines()
    ]
    assert [e["event"] for e in events] == ["selection", "outcome"]
    assert all(e["decision_id"] == result.decision_id for e in events)
    assert not any(
        dl._accepts_alternate(row)
        for row, _, _ in rank_results(
            catalog_sample()[:1] + catalog_sample()[2:4], ARTIST, SONG, None, cfg
        )
    )


def test_competing_release_with_a_clear_album_reference():
    rows = [dict(r, _reference_album="Tú y Yo (En Vivo)") for r in catalog_sample()]
    assert simulate(rows[::-1])["selected"] == "E_ryat31qT8"
