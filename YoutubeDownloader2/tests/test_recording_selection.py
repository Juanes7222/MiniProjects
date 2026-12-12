"""Selection regressions from the reviewed library and simulated decision responses."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from ytdl_core import search, decision_questions as dq
from ytdl_core.config import Config
from ytdl_core.scorer import rank_results
from ytdl_core.jev import JevClassifier
from ytdl_core.matching import rule_key
from ytdl_core.utils import strip_featuring
from ytdl_core.channels import ChannelTrust
from ytdl_core.fingerprint import _score_matches

CASES = json.loads(Path(__file__).with_name("selection_cases.json").read_text(encoding="utf8"))
GLORIA = next(c for c in CASES if c["song"] == "De Gloria En Gloria")


def rank(c, rows, cfg=None):
    return rank_results(rows, c["artist"], c["song"], None, cfg or Config())


@pytest.mark.parametrize("case", CASES, ids=[c["song"] for c in CASES])
def test_historical_suspects_do_not_auto_download(case):
    rows = rank(case, [case["previous"]])
    assert rows[0][1] == dq.HARD_REJECT_SCORE
    client = JevClassifier()
    with patch.object(client, "_evaluate") as evaluate:
        assert client.select(case["artist"], case["song"], [rows[0][0]])[0] is None
        evaluate.assert_not_called()


@pytest.mark.parametrize("reverse", [True, False])
def test_original_performance_beats_alias_and_instrumental(reverse):
    pool = [GLORIA["previous"], *GLORIA["competitors"]]
    if reverse:
        pool.reverse()
    rows = rank(GLORIA, pool)
    assert rows[0][0]["id"] in GLORIA["expected"]
    blocked = {r["id"]: r.get("_review_reason") for r, s, _ in rows if s < 0}
    assert blocked["0O2XfbxNIPc"] == "alias_only"
    assert blocked["weT0GESfRbk"] == "backing_album"


def test_explicit_edition_and_feedback():
    cfg = Config()
    key = rule_key(GLORIA["artist"], GLORIA["song"])
    cfg.SELECTION_RULES[key] = {"album": "Tú y Yo (En Vivo)"}
    rows = rank(GLORIA, GLORIA["competitors"], cfg)
    assert [r["id"] for r, s, _ in rows if s > 0] == ["E_ryat31qT8"]
    cfg.SELECTION_RULES[key] = {"reject": ["youtube:E_ryat31qT8"]}
    assert rank(GLORIA, GLORIA["competitors"], cfg)[0][0]["id"] == "4iUEq3VOHos"


def test_replay_explains_previous_filter_and_abstains_on_missing_language():
    from tools.replay_selection import evaluate

    cfg = Config()
    cfg.SELECTION_RULES[rule_key(GLORIA["artist"], GLORIA["song"])] = {"language": "es"}
    result = evaluate(dict(GLORIA, pool=GLORIA["competitors"]), None, cfg)
    assert result["previous_filter_reason"] == "alias_only"
    assert result["heuristic"] in GLORIA["expected"]
    assert result["selected"] is None


def test_corrected_term_boundaries():
    for title in ("With or Without You", "Left Behind", "Earth, Wind & Fire"):
        assert strip_featuring(title) == title
    assert strip_featuring("Song feat. Artist") == "Song"
    r = {"title": "Song Remix Karaoke", "duration": 210, "channel": "Artist"}
    assert rank_results([r], "Artist", "Song Remix", None, Config())[0][1] == -9999


def test_names_are_not_proof():
    candidate = {"title": "Song", "channel": "Artist Fans", "duration": 211}
    assert dq.provenance_signal(candidate, "Artist") == "unknown"
    assert not dq.deterministic_shield(candidate, "Artist", "Song")
    assert not dq.deterministic_shield(dict(candidate, channel="Artist - Topic"), "Artist", "Song")


def test_id_collision_preserves_distinct_recordings_and_counts_sources_once():
    a = dict(id="A", title="Song", duration=202, channel="X")
    b = dict(a, id="B")
    c = dict(a, id="C", title="Another")
    result = search._dedup_results(
        [a, b, c, b, dict(b, _source="ytmusic_api"), dict(b, _source="soundcloud")]
    )
    assert [(r["id"], r["_source_count"]) for r in result] == [
        ("A", 1),
        ("B", 2),
        ("C", 1),
        ("B", 1),
    ]


@pytest.mark.parametrize("k", [10, 30, 60])
def test_rrf_keeps_late_queries(k):
    groups = [[{"id": str(i) + str(j)} for j in range(10)] for i in range(3)]
    groups[1][1] = {"id": "00"}
    items = search.fuse_queries(["q1", "q2", "q3"], groups, "youtube", 20, k)
    assert len(items) == 20
    assert {"00", "10", "20"} <= {r["id"] for r in items}
    assert items[0]["_rrf"] == pytest.approx(1 / (k + 1) + 1 / (k + 2))


def test_single_worker_shared_by_two_songs():
    with (
        patch.object(search, "search_source", return_value=[]),
        patch.object(search, "search_ytmusic_official", return_value=[]),
        ThreadPoolExecutor(1) as network,
        ThreadPoolExecutor(2) as callers,
    ):
        jobs = [
            callers.submit(
                search.search_all_sources,
                "Artist",
                song,
                ["youtube"],
                {},
                executor=network,
                cache=False,
            )
            for song in ("A", "B")
        ]
        assert [f.result(timeout=3) for f in jobs] == [[], []]


def test_negative_cache_excludes_errors():
    with (
        patch.object(search.caches, "get") as store,
        patch.object(search, "search_source", side_effect=TimeoutError),
    ):
        store.return_value.get_json.return_value = None
        assert not search.search_all_sources("A", "S", ["soundcloud"], {})
        store.return_value.put_json.assert_not_called()


def test_channel_evidence_is_scoped_to_id_and_artist():
    cfg = Config()
    cfg.SELECTION_RULES["a::song"] = {"reject": ["youtube:video"]}
    row = {
        "channel": "Name",
        "channel_url": "https://youtube.com/channel/1",
        "status": "downloaded",
        "url": "https://youtube.com/watch?v=video",
    }
    trust = ChannelTrust.from_state({"downloads": {"A::Song": row}}, cfg)
    assert trust.recording_bonus({"channel_id": "1"}, "A") < 0
    assert trust.recording_bonus({"channel_id": "1"}, "Other") == 0
    assert trust.recording_bonus({"channel_id": "2"}, "A") == 0


def test_recording_id_is_available_on_confirmation():
    matches = []
    assert _score_matches(
        [(0.93, "mbid", "Song", "Artist")], "Artist", "Song", Config(), None, matches.append
    )[0]
    assert matches == ["mbid"]


def fake_response(state, questions, model, performer="requested"):
    out = {}
    for key, q in questions.items():
        if key.endswith("::song"):
            assert "channel" not in q["instructions"]["candidate"]
            out[key] = {"noul": 0.95}
        else:
            winner = performer if key.endswith("::artist") else "unknown"
            out[key] = {"probabilities": {opt: float(opt == winner) for opt in q["criteria"]}}
    return out


@pytest.mark.parametrize("provider", ["kev", "jev", "decider"])
def test_explicit_veto_survives_download_policy(provider, tmp_path, spy_events):
    from ytdl_core.core import MusicDownloader

    c = JevClassifier()
    dl = MusicDownloader(events=spy_events, **{provider + "_classifier": c})
    with (
        patch(
            "ytdl_core.core.search_all_sources",
            return_value=[dict(id="1", channel="Artist", title="Song", duration=200, url="u")],
        ),
        patch.object(
            c, "_evaluate", side_effect=lambda *args: fake_response(*args, performer="other")
        ),
        patch("ytdl_core.core.execute_download") as download,
    ):
        result = dl.download("Artist", "Song", tmp_path)
        assert result.decision_needs_review
        assert "artist" in result.reason
        download.assert_not_called()


def test_adaptive_budget_and_separation():
    c = JevClassifier(max_questions=4, threshold=0.35)
    rows = rank(GLORIA, GLORIA["competitors"])
    with patch.object(c, "_evaluate", side_effect=fake_response) as call:
        best, _ = c.select(GLORIA["artist"], GLORIA["song"], [r for r, _, _ in rows])
    assert best["id"] in GLORIA["expected"]
    assert not best["_decision_stability_measured"]
    assert 0 <= best["_decision_probability"] <= 1
    assert sum(len(args[0][1]) for args in call.call_args_list) <= 4
    assert not any("reference" in k for k in call.call_args_list[0].args[1])


def test_live_title_without_requested_performer_is_rejected():
    row = {
        "title": "De Gloria en Gloria",
        "artists": ["Otro"],
        "channel": "Marcos Witt Oficial",
        "duration": 230,
    }
    assert rank(GLORIA, [row])[0][0]["_review_reason"] == "different_credit"


def test_numeric_song_title_keeps_its_number():
    r = {"title": "Artist - 99 Red Balloons", "duration": 230, "channel": "Artist"}
    assert rank_results([r], "Artist", "99 Red Balloons", None, Config())[0][1] > 0


def test_model_calibration_requires_independent_artists():
    from tools.train_selection import samples

    with pytest.raises(ValueError, match="more than one split"):
        samples(
            [dict(artist="A", song="S", pool=[], expected=[], split=s) for s in ("train", "test")]
        )


def test_active_language_policy_does_not_approve_uncertain_audio(tmp_path):
    from ytdl_core.core import MusicDownloader

    cfg = Config(LANGUAGE_MODEL="local")
    dl = MusicDownloader(config=cfg)
    for code, expected in (("pt", False), (None, False), ("es", True)):
        path = tmp_path / "clip"
        path.write_bytes(b"stub")
        with (
            patch("ytdl_core.core.download_partial", return_value=path),
            patch("ytdl_core.language.inspect_language", return_value=(code, [])),
        ):
            assert dl._language_matches({"_language_required": "es"}, "url", tmp_path) is expected
        assert not path.exists()


def test_feedback_only_applies_to_the_requested_song():
    cfg = Config(
        SELECTION_RULES={
            rule_key(GLORIA["artist"], GLORIA["song"]): {"reject": ["youtube:E_ryat31qT8"]}
        }
    )
    row = next(r for r in GLORIA["competitors"] if r["id"] == "E_ryat31qT8")
    assert rank(GLORIA, [row], cfg)[0][0]["_review_reason"] == "user_rejected"
    assert rank_results([dict(row, title="Song")], GLORIA["artist"], "Song", None, cfg)[0][1] > 0


def test_identical_titles_logged_by_id(tmp_path):
    from ytdl_core.core import MusicDownloader

    path = tmp_path / "log.jsonl"
    dl = MusicDownloader(config=Config(DECISION_CALIBRATION_LOG=str(path)))
    rows = rank(GLORIA, GLORIA["competitors"])
    dl._log_decision_calibration(GLORIA["artist"], GLORIA["song"], rows, rows[0][0])
    logged = json.loads(path.read_text(encoding="utf8"))
    assert [c["id"] for c in logged["candidates"] if c["selected"]] == [rows[0][0]["id"]]


def test_no_vote_for_unsupported_channel_name():
    entry = {
        "channel": "La Banda",
        "channel_url": "https://youtube.com/channel/UC1",
        "status": "downloaded",
    }
    trust = ChannelTrust.from_state({"downloads": {f"A::{n}": entry for n in range(20)}})
    assert trust.recording_bonus({"channel_id": "UC1"}, "A") == 0


def test_manual_review_excludes_video_without_deleting_file(tmp_path):
    from ytdl_core.cli.review import reject_recording
    from ytdl_core.matching import load_rules

    path = tmp_path / "rules.json"
    cfg = Config(SELECTION_RULES_PATH=str(path))
    media = tmp_path / "clip.mp3"
    media.write_bytes(b"unchanged")
    cand = dict(
        key="A::B",
        song="B",
        artist="A",
        entry=dict(source="youtube", url="https://youtube.com/watch?v=123"),
        path=media,
    )
    reject_recording(cfg, cand)
    reject_recording(cfg, cand)
    assert load_rules(path)["a::b"]["reject"] == ["youtube:123"]
    assert media.read_bytes() == b"unchanged"


def test_ranker_never_overrides_user_rejection():
    from ytdl_core.learned import FEATURES

    cfg = Config(SELECTION_RANKER=dict(weights=[0] * len(FEATURES), bias=5, scale=1, offset=0))
    cfg.SELECTION_RULES[rule_key(GLORIA["artist"], GLORIA["song"])] = {
        "reject": ["youtube:E_ryat31qT8"]
    }
    rows = rank(GLORIA, GLORIA["competitors"], cfg)
    assert rows[0][0]["id"] == "4iUEq3VOHos"
    assert rows[0][0]["_calibrated_probability"] > 0.95
    assert all(score < 0 for _, score, _ in rows[1:])


def test_backing_album_and_alias_block_standalone_score():
    from ytdl_core.scorer import score_youtube_result

    for item in [
        GLORIA["previous"],
        next(r for r in GLORIA["competitors"] if r["id"] == "weT0GESfRbk"),
    ]:
        assert (
            score_youtube_result(item, GLORIA["artist"], GLORIA["song"], None, Config())[0] == -9999
        )
