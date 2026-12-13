"""LambdaMART export, local audio safeguards and supervision priority."""

from __future__ import annotations

import json
from threading import Event, Lock
from unittest.mock import patch

import pytest

from tools.train_lambdamart import feedback_groups, groups
from ytdl_core.acoustic import conflict, fingerprint_distance, summarize
from ytdl_core.active_review import capture_competition, prioritize
from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.learned import FEATURES, load_ranker, predict
from ytdl_core.matching import rule_key
from ytdl_core.result import DownloadResult
from ytdl_core.scorer import rank_results
from ytdl_core.state import state_detail


def tree(tmp_path, node):
    path = tmp_path / "model.json"
    model = dict(kind="lambdamart", features=list(FEATURES), trees=[node], scale=1, offset=0)
    path.write_text(json.dumps(model), encoding="utf8")
    return load_ranker(path)


def test_lambdamart_affects_eligible_rows_only(tmp_path):
    model = tree(tmp_path, [7, 0.7, -4, 4])
    assert predict({"duration": 202, "_reference_duration": 202}, model) > 0.9
    cfg = Config(
        SELECTION_RANKER=model,
        SELECTION_RULES={rule_key("Artist", "Song"): {"reject": ["youtube:x"]}},
    )
    row = dict(
        id="x",
        title="Song",
        artists=["Artist"],
        channel="Artist",
        duration=202,
        _source="ytmusic_api",
    )
    ranked = rank_results([row, dict(row, id="y", duration=205)], "Artist", "Song", 202, cfg)
    assert ranked[0][0]["id"] == "y"
    assert ranked[1][0]["_review_reason"] == "user_rejected" and "learned_rank" not in ranked[1][2]


@pytest.mark.parametrize(
    "node", [[1000, 0, 1, 0], [0, float("nan"), 1, 0], ["1", 0, 1, 0], {}, [1, 2, 3]]
)
def test_invalid_tree_rejected(tmp_path, node):
    with pytest.raises(ValueError):
        tree(tmp_path, node)


def test_training_requires_independent_artists():
    with pytest.raises(ValueError, match="more than one"):
        groups([dict(artist="Carlos", split=s) for s in ("train", "test")], "exact")


def test_review_pairs_only_use_same_song_and_explicit_labels(tmp_path):
    def record(accepted, code):
        media = "youtube:" + code
        return dict(
            media=media,
            accepted=accepted,
            training=dict(media=media, features=dict.fromkeys(FEATURES, 1)),
        )

    positive, negative = record(True, "x"), record(False, "y")
    rules = {
        "A::S": dict(accept=["youtube:x"], history=[positive]),
        "A::T": dict(reject=["youtube:y"], history=[negative]),
    }
    path = tmp_path / "rules.json"
    path.write_text(json.dumps(rules))
    assert not feedback_groups(path)
    rules["A::S"].update(reject=["youtube:y"], history=[positive, negative, negative])
    path.write_text(json.dumps(rules))
    assert sum(map(len, feedback_groups(path).values())) == 1


def test_local_fingerprint_ignores_small_offsets_and_rejects_flat_sequences():
    frames = list(range(400))
    assert fingerprint_distance(frames, [110] * 8 + frames) == 0
    assert fingerprint_distance([1] * 400, frames) is None
    assert fingerprint_distance(frames[:140], frames) is None
    assert fingerprint_distance(frames, [x ^ 0xFFFFFFFF for x in frames]) > 0.5


def test_abstain_on_short_uncertain_or_bilingual_audio():
    assert summarize([], [])["vocals"] == "unknown"
    assert summarize([-40] * 5, [])["vocals"] == "unknown"
    assert summarize([-20] * 10, [])["vocals"] == "unknown"
    for votes in ([("es", 0.95), ("pt", 0.98)], [("es", 0.7), ("es", 0.9)], [("es", 0.98)]):
        info = summarize([-7] * 7, votes)
        assert not info["language"]
        assert conflict(info, "Song", {}, "es")


def test_requested_instrumental_and_language_overrides():
    info = summarize([-45] * 7, [])
    assert not conflict(info, "Song (Pista)", {}, "es")
    assert conflict(info, "Song", {}, "")
    info = summarize([-10] * 7, [("pt", 0.9), ("pt", 0.9)])
    assert conflict(info, "Song", {}, "es")
    assert not conflict(info, "Song", {"language": "pt-BR"}, "es")
    assert conflict(info, "Song (Instrumental)", {}, "")
    assert conflict(info, "Song", {"reference_audio": "track.mp3"}, "")


def fetch(dl, tmp_path, primary, alternates, result):
    return dl._download_with_fallback(
        [(e, 150, {}) for e in alternates],
        primary,
        "Artist",
        "Song",
        tmp_path,
        "mp3",
        "192",
        Event(),
        {},
        Lock(),
        "u",
        180,
        result,
    )


@pytest.mark.parametrize(
    "probe",
    [
        {"vocals": "likely_instrumental"},
        {"vocals": "unknown"},
        {"vocals": "present", "language": "pt"},
        RuntimeError("offline"),
    ],
)
def test_rejected_sample_blocks_even_after_verified_fingerprint(tmp_path, probe):
    dl = MusicDownloader(config=Config(AUDIO_MODELS="folder", AUDIO_LANGUAGE="es"))
    clip = tmp_path / "partial.mp3"
    clip.touch()
    entry = dict(url="u", _composite_score=160)
    result = DownloadResult("Artist", "Song", fingerprint_verified=True)
    with (
        patch("ytdl_core.core.download_partial", return_value=clip) as sample,
        patch("ytdl_core.core.verify_fingerprint", return_value=(True, 0.99, "Song")),
        patch.object(dl._fingerprint_cache, "put"),
        patch("ytdl_core.acoustic.inspect_local", side_effect=[probe]),
        patch("ytdl_core.core.execute_download") as download,
    ):
        assert dl._fingerprint_one("u", "Artist", "Song", tmp_path, audio_entry=entry)[0]
        assert fetch(dl, tmp_path, entry, [], result)[0] is None
        assert not clip.exists() and sample.call_count == 1
        download.assert_not_called()
        assert result.decision_needs_review and state_detail(result)["audio_evidence"]["reason"]


def test_alternate_uses_its_own_audio_and_verdict(tmp_path):
    dl = MusicDownloader(config=Config(AUDIO_MODELS="folder", AUDIO_LANGUAGE="es"))
    result = DownloadResult("Artist", "Song")
    first = dict(url="u", id="x", _audio_evidence=dict(reason="wrong language"))
    alternate = dict(url="v", id="y", duration=220, _composite_score=150)
    clip = tmp_path / "sample"
    clip.touch()
    with (
        patch.object(dl, "_fingerprint_check", return_value=(True, 0.92, "Song", "ok")),
        patch("ytdl_core.core.download_partial", return_value=clip) as sample,
        patch(
            "ytdl_core.acoustic.inspect_local", return_value=dict(vocals="present", language="es")
        ),
        patch("ytdl_core.core.execute_download", return_value=(tmp_path / "final", "")) as download,
    ):
        _, _, used = fetch(dl, tmp_path, first, [alternate], result)
        assert used is alternate
        dl._adopt_candidate(result, used)
        assert result.audio_evidence["language"] == "es"
        assert sample.call_args.args[0] == download.call_args.args[0] == "v"


def test_competition_flags_close_disagreement_without_relabelling():
    winner = dict(id="w", _decision_ranking_score=0.86, _heuristic_score=100, _composite_score=85)
    rival = dict(id="r", _decision_ranking_score=0.85, _heuristic_score=150, _composite_score=84)
    veto = dict(rival, id="v", _decision_approved=False, _decision_ranking_score=0.99)
    capture_competition([(r, 0, {}) for r in (winner, rival, veto)])
    assert winner["_competition"] == dict(
        runner="youtube:r", gap=0.01, close=True, disagreement=True
    )
    assert "_competition" not in veto


def test_active_queue_diversifies_and_preserves_manual_labels():
    def candidate(artist, song, p=0.5, path="track"):
        return dict(
            artist=artist,
            song=song,
            key=artist + "::" + song,
            path=path,
            entry=dict(id=song, acceptance_probability=p),
        )

    queue = [
        candidate("A", "x"),
        candidate("A", "y"),
        candidate("B", "z"),
        candidate("B", "q", 0.99),
        candidate("A", "w", path=None),
    ]
    assert [c["song"] for c in prioritize(queue, {})] == ["x", "z", "y", "q", "w"]
    rules = {rule_key("A", "x"): {"reject": ["youtube:x"]}}
    order = prioritize(queue, rules)
    assert order[-2]["song"] == "x" and order[-1]["song"] == "w"
    assert "priority" not in queue[0]


def test_active_flags_are_explicit():
    with pytest.raises(SystemExit):
        parse_args(["--file", "song.json", "--active-review"])
    with pytest.raises(SystemExit):
        parse_args(["--file", "song.json", "--audio-language", "es"])
    args = parse_args(["--file", "song.json", "--review", "--active-review"])
    assert args.active_review
