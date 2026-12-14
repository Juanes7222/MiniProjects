"""Offline tests for local alignment, batch isolation, feedback and resource limits."""

import json
import random
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from ytdl_core import performance
from ytdl_core.audio_match import align, describe, frames
from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.manual import compare_clips
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.decider import DeciderClassifier
from ytdl_core.downloader import is_fatal_download_error
from ytdl_core.jev import JevEvaluationError
from ytdl_core.kev import KevClassifier
from ytdl_core.kev_server import KevServerManager
from ytdl_core.result import DownloadResult
from ytdl_core.reuse import SessionMemo
from ytdl_core.search import search_with_variants


def stream(seed, n=720):
    rng = random.Random(seed)
    return [rng.getrandbits(32) for _ in range(n)]


def test_alignment_accepts_long_offset_noise_and_signed_frames():
    a = stream(1)
    b = stream(2, 145) + [((x ^ 7) + 2**31) % 2**32 - 2**31 for x in a]
    match = align(b, a)
    assert match["verdict"] == "match"
    assert match["offset_seconds"] == pytest.approx(17.95, abs=0.05)
    assert match["fingerprint_distance"] == pytest.approx(3 / 32)
    assert align(a, b)["offset_seconds"] == -match["offset_seconds"]
    assert "desfase" in describe(match)


def test_intro_repetition_and_sparse_audio_are_not_identity():
    first, other = stream(1), stream(2)
    assert align(first, other)["verdict"] == "different"
    assert align(first, first[:260] + other[260:])["verdict"] == "different"
    assert align(first, first[:564] + other[564:])["verdict"] == "uncertain"
    for clip in [first[:150], [1] * 800, first[:68] + [3] * 650]:
        assert align(clip, clip)["verdict"] == "insufficient"
    assert "desfase" not in describe(align(first, other))


def test_cached_fingerprint_invalidation_and_missing_file(tmp_path):
    path = tmp_path / "a.wav"
    path.write_bytes(b"first")
    run = SimpleNamespace(returncode=0, stdout=json.dumps({"fingerprint": stream(2)}))
    with (
        patch("ytdl_core.audio_match.find_fpcalc", return_value="stub"),
        patch("ytdl_core.audio_match.subprocess.run", return_value=run) as tool,
    ):
        assert frames(path) == frames(path)
        assert tool.call_count == 1
        path.write_bytes(b"replacement")
        frames(path)
        frames(path, cache=False)
        assert tool.call_count == 3
        path.unlink()
        with pytest.raises(FileNotFoundError):
            frames(path)


def test_ab_uses_temporary_samples_and_never_modifies_local_audio(tmp_path):
    local = tmp_path / "song.mp3"
    local.write_bytes(b"original")
    args = SimpleNamespace(cookies_browser=None, cookies=None, proxy=None)
    samples = []

    def partial(url, folder, *args):
        assert url == "https://www.youtube.com/watch?v=E_ryat31qT8"
        clip = folder / "sample.mp3"
        clip.write_bytes(b"sample")
        samples.append(clip)
        return clip

    with (
        patch("ytdl_core.downloader.download_partial", side_effect=partial),
        patch("ytdl_core.audio_match.compare_files", side_effect=ValueError("unreadable")),
    ):
        with pytest.raises(ValueError, match="unreadable"):
            compare_clips([{"local": True}, {"id": "E_ryat31qT8"}], local, args, Config())
    assert local.read_bytes() == b"original" and not samples[0].exists()


def test_reference_is_mandatory_without_language_models(tmp_path):
    dl = MusicDownloader(
        config=Config(SELECTION_RULES={"a::s": {"reference_audio": "reference.wav"}})
    )
    assert dl._uses_audio("A", "S")
    for verdict in ("insufficient", "uncertain", "different", "match"):
        entry = {}
        with (
            patch("ytdl_core.audio_match.compare_files", return_value={"verdict": verdict}),
            patch("ytdl_core.acoustic.inspect_local") as slow,
        ):
            dl._inspect_audio(entry, tmp_path / "clip", "A", "S")
        assert bool(entry["_audio_evidence"]["reason"]) == (verdict != "match")
        slow.assert_not_called()


def test_reference_resolves_only_close_unblocked_releases(tmp_path):
    dl = MusicDownloader()
    rows = [
        dict(
            id=str(i),
            url=str(i),
            _risk_before_release=False,
            _release_conflict=True,
            _edition_risk=True,
        )
        for i in range(5)
    ]
    rows[0]["_review_reason"] = "alias_only"
    rows[2]["_required_recording"] = "required"
    result = DownloadResult("A", "S")
    with patch.object(
        dl,
        "_check_audio",
        side_effect=[{"verdict": "different"}, {"verdict": "match"}, {"verdict": "insufficient"}],
    ) as check:
        best = dl._resolve_by_audio(
            [(row, 120, {}) for row in rows], "A", "S", tmp_path, result, threading.Event()
        )
    assert best is rows[2] and best["_required_recording"] == "required"
    assert not best["_release_conflict"] and not best["_edition_risk"]
    assert check.call_count == 3 and len(result.selection_trace["audio_checks"]) == 3
    assert rows[0]["_review_reason"] == "alias_only"
    assert rows[-1]["_review_reason"] == "reference_not_confirmed"


@pytest.mark.parametrize("classifier", [DeciderClassifier, KevClassifier])
def test_packed_questions_preserve_candidate_keys_and_repeat_independence(classifier):
    client = classifier(model="test")
    prompt = {"type": "noul", "criteria": {"true": "yes", "false": "no"}}
    questions = {"a": prompt, "b": prompt}

    def respond(state, packed, model):
        return {key: {"noul": 0.8} for key in packed}

    with patch.object(client, "_evaluate", side_effect=respond) as evaluate:
        first = client.recording_batch({"target": "x"}, questions, None, 1)
        assert set(first) == {"a", "b"} and len(evaluate.call_args.args[1]) == 1
        first["a"]["noul"] = 0.01
        assert client.recording_batch({"target": "x"}, questions, None, 1)["b"]["noul"] == 0.8
        assert evaluate.call_count == 1
        client.recording_batch({"target": "other"}, questions, None, 1)
        client.recording_batch({"target": "x"}, questions, "new-model", 1)
        for _ in range(2):
            client.recording_batch({"target": "x"}, questions, None, 2)
        assert evaluate.call_count == 5 and len(evaluate.call_args.args[1]) == 2
        assert client.telemetry()["questions_sent"] == 7
        assert client.telemetry()["questions_saved"] == 3
        client.reuse_enabled = False
        client.recording_batch({"target": "x"}, questions, None, 1)
        assert evaluate.call_count == 6


def test_invalid_answers_not_reused():
    client = KevClassifier()
    question = {"a": {"criteria": {"true": "yes", "false": "no"}}}
    with patch.object(client, "_evaluate", side_effect=[{}, {"a": {"noul": 1}}]):
        with pytest.raises(JevEvaluationError):
            client.recording_batch({}, question, None, 1)
        assert client.recording_batch({}, question, None, 1)["a"]["noul"] == 1


def test_simultaneous_calls_and_copy_isolation():
    memo = SessionMemo(capacity=1)
    ready = threading.Event()
    release = threading.Event()

    def produce():
        ready.set()
        assert release.wait(4)
        return [{"id": 1}]

    with ThreadPoolExecutor(max_workers=2) as pool:
        a = pool.submit(memo.run, "song", produce)
        assert ready.wait(2)
        b = pool.submit(memo.run, "song", produce)
        release.set()
        a.result()[0]["id"] = 2
        assert b.result() == [{"id": 1}]
    assert memo.misses == 1
    memo.run("other", lambda: 1)
    assert memo.run("song", lambda: 3) == 3


def test_query_memo_never_stores_partial_failure_and_respects_limits():
    opts = dict(query_memo=SessionMemo(), max_results=12)

    def fetch(q, source, options):
        if source_mock.call_count == 1:
            options["_search_error"].set()
        return [{"id": "x", "title": "t", "_source": source}]

    with patch("ytdl_core.search.search_source", side_effect=fetch) as source_mock:
        for limit in [12, 12, 12, 30]:
            search_with_variants("a", "b", "youtube", dict(opts, max_results=limit), queries=["q"])
    assert source_mock.call_count == 3


def test_admission_respects_caps_and_recovers_from_cpu_ram_and_gpu_pressure():
    controller = performance.Admission({"search": 5, "verify": 1}, sample=lambda: None)
    controller.adjust(99, 40)
    assert controller.limits["search"] == 5
    controller.adjust(99, 40)
    assert controller.limits["search"] == 2
    controller.adjust(0, 35, 98)
    assert controller.limits["search"] == 1
    for _ in range(30):
        controller.adjust(10, 20, 50)
    assert controller.limits == controller.caps
    controller.adjust(10, 96)
    assert controller.limits["search"] == 1
    with pytest.raises(RuntimeError), controller.slot("verify", threading.Event()):
        raise RuntimeError()
    assert controller.in_use["verify"] == 0


def test_history_only_counts_feedback_for_actual_decision_and_media(tmp_path):
    r = DownloadResult(
        "private-artist",
        "private-song",
        status="downloaded",
        decision_id="decision",
        source="ytmusic_api",
        final_candidate_id="video",
        stage_ms={"search": 90, "retrieval": 80, "download": 20},
    )
    report = performance.summarize([r], 2, "kev", None, {})
    assert report["bottleneck"] == "search"
    assert "private" not in json.dumps(report)
    performance.record(tmp_path, report)
    assert performance.history(tmp_path, {})[0]["reviewed_precision"] is None
    vote = dict(media="youtube:video", decision_id="decision", accepted=True)
    events = [dict(vote, media="youtube:other"), dict(vote, decision_id="old")]
    rules = {"a::b": {"history": events}}
    assert performance.history(tmp_path, rules)[0]["reviewed"] == 0
    events.extend([vote, dict(vote, accepted=False)])
    row = performance.history(tmp_path, rules)[0]
    assert row["reviewed"] == 1 and row["reviewed_precision"] == 0


def test_cli_modes_and_nonretryable_format(tmp_path):
    assert parse_args(["--performance"]).performance
    assert parse_args(["--compare-audio", "one", "two"]).compare_audio == [Path("one"), Path("two")]
    with pytest.raises(SystemExit):
        parse_args(["--performance", "--kev"])
    assert is_fatal_download_error("Requested format is not available")
    assert not is_fatal_download_error("HTTP Error 429")
    env = KevServerManager(root=tmp_path, low_memory=True)._environment()
    assert env["KEV_CUDA_GRAPHS"] == env["KEV_PREFIX_CACHE"] == "0"


def test_download_refuses_wrong_audio_before_file_write(tmp_path):
    cfg = Config(SELECTION_RULES={"a::song": {"reference_audio": "ref.wav"}})
    dl = MusicDownloader(config=cfg, skip_fingerprint=True, delay=(0, 0))
    row = dict(
        id="abc",
        title="Song",
        artists=["A"],
        channel="A",
        duration=220,
        webpage_url="https://example.org/a",
        _source="youtube",
    )
    clip = tmp_path / "partial.mp3"
    clip.write_bytes(b"partial")
    with (
        patch("ytdl_core.core.search_all_sources", return_value=[row]),
        patch("ytdl_core.core.download_partial", return_value=clip) as sample,
        patch("ytdl_core.audio_match.compare_files", return_value={"verdict": "different"}),
        patch("ytdl_core.core.execute_download") as transfer,
    ):
        result = dl.download_batch({"A": ["Song"]}, tmp_path)[0]
    sample.assert_called_once()
    transfer.assert_not_called()
    assert not clip.exists()
    assert result.status == "failed" and result.decision_needs_review
    assert result.audio_evidence["verdict"] == "different"
    history = performance.history(tmp_path, {})
    assert history[0]["statuses"] == {"failed": 1}
    assert history[0]["reviews"] == 1
