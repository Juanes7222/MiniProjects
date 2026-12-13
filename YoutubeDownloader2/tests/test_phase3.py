"""Regression tests for pooled retrieval, human labels and calibrated acceptance."""

import json
from unittest.mock import patch

import pytest

from tools.acceptance import reviewed, compare
from tools.artist_index import build_index
from tools.catalog_experiment import release_cases
from tools.replay_selection import frozen_pool
from tools.train_selection import feedback_samples
from ytdl_core.cli.review import save_feedback
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.discography import load_index
from ytdl_core.learned import acceptance, load_acceptance, features, load_ranker, predict
from ytdl_core.matching import load_rules, rule_key
from ytdl_core.result import DownloadResult
from ytdl_core.scorer import rank_results
from ytdl_core.search import supplement_catalog
from ytdl_core.state import state_detail

ARTIST, SONG = "El Grupo", "Una luz"
VID = "abcdefghijk"


def track(title, code=VID, artist_id="channel"):
    return [title, code, [dict(name=ARTIST, id=artist_id)], None, 202, True]


def album(directory, name, tracks):
    (directory / ("al-" + name)).write_text(
        json.dumps([name, "2001", None, tracks]), encoding="utf8"
    )


def index(directory):
    data = build_index(directory)
    path = directory / "index.json"
    path.write_text(json.dumps(data), encoding="utf8")
    return load_index(path)


def test_fuse_after_both_rounds_and_reserve_catalogue():
    rounds = []
    for q in ("a", "b"):
        rows = [{"id": q + str(i)} for i in range(3)] + [{"id": "consensus"}]
        rounds.append(dict(queries=[q], batches=[rows], source="youtube", cap=3))
    pool = frozen_pool(
        {"rounds": rounds, "catalog": [dict(id="album", _source="ytmusic_album")]}, 30
    )
    assert {r["id"] for r in pool} == {"a0", "b0", "consensus", "album"}
    assert next(r["_rrf"] for r in pool if r["id"] == "consensus") == pytest.approx(2 / 34)


def test_recover_explicitly_accepted_video_when_search_misses():
    from ytdl_core.search import search_all_sources

    cfg = Config(SELECTION_RULES={rule_key(ARTIST, SONG): {"accept": ["youtube:" + VID]}})
    with (
        patch("ytdl_core.search.search_with_variants", return_value=[]),
        patch("ytdl_core.search.search_ytmusic_official", return_value=[]),
        patch("ytdl_core.search._pace_source"),
        patch("ytdl_core.search.yt_dlp.YoutubeDL") as downloader,
    ):
        extract = downloader.return_value.__enter__.return_value.extract_info
        extract.return_value = dict(id=VID, title=SONG, duration=220)
        rows = search_all_sources(ARTIST, SONG, ["youtube"], {}, config=cfg, cache=False)
    extract.assert_called_once_with("https://www.youtube.com/watch?v=" + VID, download=False)
    assert rank_results(rows, ARTIST, SONG, None, cfg)[0][0]["_confirmed"]


def test_index_excludes_ambiguous_video_even_on_other_albums(tmp_path):
    album(tmp_path, "one", [track(SONG), track("Other"), track("Good", "01234567890")])
    album(tmp_path, "two", [track(SONG), track(SONG, "yxwvutsrqpo")])
    idx = index(tmp_path)
    assert all(r["id"] != VID for r in idx["el grupo"]["tracks"])
    assert not list(release_cases(tmp_path))


def test_local_album_recovery_keeps_the_requested_edition(tmp_path):
    album(tmp_path, "A", [track(SONG)])
    album(tmp_path, "B", [track(SONG + " (En Vivo)")])
    cfg = Config(
        ARTIST_INDEX=index(tmp_path), SELECTION_RULES={rule_key(ARTIST, SONG): {"album": "A"}}
    )
    rows = supplement_catalog([], ARTIST, SONG, cfg, {})
    assert len(rows) == 1 and rows[0]["album"] == "A"
    assert rows[0]["webpage_url"].endswith(VID)
    assert rank_results(rows, ARTIST, SONG, None, cfg)[0][1] >= cfg.SCORE_THRESHOLD_REJECT
    assert not supplement_catalog([], ARTIST, "Una", cfg, {})
    cfg.SELECTION_RULES[rule_key(ARTIST, SONG)]["reject"] = ["youtube:" + VID]
    assert rank_results(rows, ARTIST, SONG, None, cfg)[0][0]["_review_reason"] == "user_rejected"


def test_index_takes_priority_over_partial_batch(tmp_path):
    album(tmp_path, "Album", [track(SONG), track("Otra luz", "01234567890")])
    cfg = Config(ARTIST_INDEX=index(tmp_path), ARTIST_REPERTOIRE={"el grupo": [SONG]})
    rows = supplement_catalog([], ARTIST, SONG, cfg, {})
    with patch("ytdl_core.scorer.title_weights", return_value={}) as weights:
        rank_results(rows, ARTIST, SONG, None, cfg)
    assert set(weights.call_args.args[2]) == {SONG, "Otra luz"}


def test_history_is_persistent_while_labels_are_latest_only(tmp_path):
    path = tmp_path / "rules.json"
    cfg = Config(SELECTION_RULES_PATH=str(path))
    result = DownloadResult(ARTIST, SONG)
    entry = dict(
        id=VID,
        _main_title=SONG,
        _decision_provider="Kev",
        _decision_model="m",
        _decision_score=0.9,
        _decision_contract=6,
        _reference_duration=200,
        duration=202,
    )
    MusicDownloader._copy_decision(result, entry)
    cand = dict(
        artist=ARTIST, song=SONG, key=ARTIST + "::" + SONG, entry=dict(state_detail(result), id=VID)
    )
    for decision in (False, True):
        save_feedback(cfg, cand, decision)
    rules = load_rules(path)
    history = rules[rule_key(ARTIST, SONG)]["history"]
    assert [e["accepted"] for e in history] == [False, True]
    assert len(list(reviewed(rules))) == 1 and list(reviewed(rules))[0][-1] == 1
    assert history[1]["training"]["features"]["duration_proximity"] == pytest.approx(0.6)
    with pytest.raises(ValueError, match="Missing"):
        feedback_samples(path)
    cand["entry"]["id"] = "different"
    save_feedback(cfg, cand, False)
    assert len(list(reviewed(load_rules(path)))) == 1


def test_reviewed_media_cannot_be_its_own_training_evidence():
    result = DownloadResult(ARTIST, SONG)
    MusicDownloader._copy_decision(result, dict(id=VID, _main_title=SONG, _confirmed=True))
    assert result.selection_snapshot is None


def test_legacy_ranker_and_proximity(tmp_path):
    from ytdl_core.learned import LEGACY_FEATURES

    f = tmp_path / "old.json"
    f.write_text(
        json.dumps(dict(features=LEGACY_FEATURES, weights=[0] * 7, bias=0, scale=1, offset=0))
    )
    assert predict({}, load_ranker(f)) == 0.5
    assert (
        features(dict(duration=211, _reference_duration=210))[-1]
        > features(dict(duration=213, _reference_duration=210))[-1]
    )


@pytest.mark.parametrize(
    "field,other",
    [("provider", "decider"), ("model", "other"), ("contract", 5), ("scope", "catalog")],
)
def test_calibration_is_scoped_to_provider_model_and_contract(field, other):
    conf = dict(scope="human", provider="kev", model="local", contract=6, scale=2, offset=-1)
    row = dict(
        _decision_provider="Kev", _decision_contract=6, _decision_model="local", _decision_score=0.5
    )
    assert acceptance(row, conf) == 0.5
    conf[field] = other
    assert acceptance(row, conf) is None


def test_album_calibration_cannot_be_installed_as_human(tmp_path):
    path = tmp_path / "study.json"
    path.write_text('{"scope":"album"}')
    with pytest.raises(ValueError, match="human"):
        load_acceptance(path)


def test_benchmark_requires_matching_manifests(tmp_path):
    paths = []
    for provider in ("kev", "decider"):
        path = tmp_path / (provider + ".json")
        path.write_text(
            json.dumps(
                dict(
                    provider=provider,
                    manifest_sha256=provider,
                    results=[],
                    capture={},
                    controls={"order_changes": 0},
                )
            )
        )
        paths.append(path)
    with patch("tools.acceptance.calibrate", return_value={}):
        with pytest.raises(ValueError, match="differ"):
            compare(paths)
