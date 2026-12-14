"""End-to-end tests for ytdl_core.core.MusicDownloader."""

from __future__ import annotations

import json
import threading
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.events import DownloaderEvents
from ytdl_core.jev import JevEvaluationError
from ytdl_core.result import DownloadResult
from tests.conftest import SpyEvents


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def spy():
    return SpyEvents()


@pytest.fixture
def config():
    return Config()


@pytest.fixture
def dl(spy, config):
    """MusicDownloader wired to SpyEvents with no delays."""
    return MusicDownloader(
        config=config,
        events=spy,
        delay=(0, 0),
        workers=1,
        no_silence_check=True,
        skip_fingerprint=True,
    )


@pytest.fixture
def output_dir(tmp_path):
    d = tmp_path / "downloads"
    d.mkdir()
    return d


def _fake_search_result(title="Artist - Song", duration=200, channel="Artist Topic", score=80):
    """Build a fake ranked candidate as select_best_result would return."""
    return {
        "title": title,
        "channel": channel,
        "uploader": channel,
        "duration": duration,
        "url": "http://example.com/video",
        "webpage_url": "http://example.com/video",
        "thumbnail": None,
        "_source": "youtube",
        "_composite_score": score,
        "_score_breakdown": {"base_match": score},
    }


def _mock_search_returns_one():
    """Patch search_all_sources to return one result, select_best_result to pick it."""
    result = _fake_search_result()

    def fake_search(artist, song, sources, opts, **kwargs):
        return [result]

    def fake_select(
    results, artist, song, mb_dur, config, console, lock, min_d, max_d, threshold, *a, **kw
):
        scored = [(result, result["_composite_score"], result["_score_breakdown"])]
        return result, scored

    return fake_search, fake_select


# ===================================================================
# Initialization
# ===================================================================


class TestInitialization:
    def test_defaults(self):
        dl = MusicDownloader()
        assert dl.config is not None
        assert dl.events is not None
        assert dl.acoustid_key is None
        assert dl.workers >= 1
        assert dl.delay == (2.0, 5.0)
        assert dl.sources == ["youtube", "soundcloud"]

    def test_custom_params(self, config, spy):
        dl = MusicDownloader(
            config=config,
            events=spy,
            acoustid_key="KEY",
            force_fingerprint=True,
            workers=4,
            delay=(1, 2),
            musicbrainz=True,
            proxy="http://proxy:8080",
        )
        assert dl.acoustid_key == "KEY"
        assert dl.force_fingerprint is True
        assert dl.workers == 4
        assert dl.delay == (1, 2)
        assert dl.musicbrainz is True
        assert dl.proxy == "http://proxy:8080"

    def test_strict_fingerprint_requires_key(self):
        with pytest.raises(ValueError, match="requires an AcoustID key"):
            MusicDownloader(require_fingerprint=True)

    def test_strict_fingerprint_cannot_be_skipped(self):
        with pytest.raises(ValueError, match="cannot be skipped"):
            MusicDownloader(
                acoustid_key="KEY",
                require_fingerprint=True,
                skip_fingerprint=True,
            )

    def test_strict_fingerprint_requires_fpcalc(self):
        with patch("ytdl_core.core.configure_fpcalc", return_value=None):
            with pytest.raises(RuntimeError, match="requires fpcalc"):
                MusicDownloader(acoustid_key="KEY", require_fingerprint=True)

    def test_workers_capped(self):
        dl = MusicDownloader(workers=999)
        assert dl.workers <= Config().MAX_WORKERS

    def test_workers_minimum_one(self):
        dl = MusicDownloader(workers=0)
        assert dl.workers == 1

    def test_threshold_default(self):
        dl = MusicDownloader()
        assert dl.score_threshold == Config().SCORE_THRESHOLD_REJECT

    def test_threshold_custom(self):
        dl = MusicDownloader(score_threshold=50)
        assert dl.score_threshold == 50


# ===================================================================
# _iter_entries (static, no mocks needed)
# ===================================================================


class TestIterEntries:
    def test_flat_entry(self):
        data = {"title": "Song", "entries": None}
        entries = list(MusicDownloader._iter_entries(data))
        assert len(entries) == 1
        assert entries[0]["title"] == "Song"

    def test_nested_entries(self):
        data = {
            "entries": [
                {"title": "Song1", "entries": None},
                {
                    "entries": [
                        {"title": "Song2", "entries": None},
                        {"title": "Song3", "entries": None},
                    ]
                },
            ]
        }
        entries = list(MusicDownloader._iter_entries(data))
        assert len(entries) == 3
        titles = [e["title"] for e in entries]
        assert titles == ["Song1", "Song2", "Song3"]

    def test_empty_entries(self):
        data = {"entries": []}
        entries = list(MusicDownloader._iter_entries(data))
        # Empty list is falsy → falls through to yield data itself
        assert len(entries) == 1

    def test_none_entries_filtered(self):
        data = {"entries": [None, {"title": "Song", "entries": None}, None]}
        entries = list(MusicDownloader._iter_entries(data))
        assert len(entries) == 1


# ===================================================================
# _persist (static)
# ===================================================================


class TestPersist:
    def test_creates_state_entry(self, tmp_path):
        state = {"downloads": {}}
        lock = threading.Lock()
        MusicDownloader._persist(
            state,
            lock,
            "Artist::Song",
            "downloaded",
            "http://url",
            "/path/file.mp3",
            "abc123",
            tmp_path,
        )
        entry = state["downloads"]["Artist::Song"]
        assert entry["status"] == "downloaded"
        assert entry["url"] == "http://url"
        assert entry["md5"] == "abc123"
        assert "timestamp" in entry

    def test_preserves_timestamp(self, tmp_path):
        state = {
            "downloads": {
                "Artist::Song": {"timestamp": "2024-01-01T00:00:00", "status": "downloaded"},
            }
        }
        lock = threading.Lock()
        MusicDownloader._persist(
            state,
            lock,
            "Artist::Song",
            "verified",
            None,
            None,
            None,
            tmp_path,
            preserve_timestamp=True,
        )
        assert state["downloads"]["Artist::Song"]["timestamp"] == "2024-01-01T00:00:00"

    def test_writes_custom_state_file(self, config, tmp_path):
        config.STATE_FILE = "custom-state.json"
        downloader = MusicDownloader(config=config, events=DownloaderEvents())
        state = {"downloads": {}}
        lock = threading.Lock()

        downloader._persist(
            state,
            lock,
            "Artist::Song",
            "downloaded",
            None,
            None,
            None,
            tmp_path,
            state_filename=config.STATE_FILE,
        )

        assert (tmp_path / config.STATE_FILE).exists()

    def test_writes_state_file(self, tmp_path):
        state = {"downloads": {}}
        lock = threading.Lock()
        MusicDownloader._persist(state, lock, "A::S", "downloaded", None, None, None, tmp_path)
        state_file = tmp_path / ".download_state.json"
        assert state_file.exists()
        loaded = json.loads(state_file.read_text())
        assert loaded["downloads"]["A::S"]["status"] == "downloaded"

    def test_records_the_full_story_of_the_attempt(self, tmp_path):
        state = {"downloads": {}}
        lock = threading.Lock()
        result = DownloadResult(
            artist="Ana Gabriel",
            song="Tú lo decidiste",
            status="downloaded",
            source="youtube",
            matched_title="Ana Gabriel - Tú lo decidiste (official video)",
            heuristic_score=88,
            composite_score=87,
            score_breakdown={"title_match": 40, "duration": 20, "channel_trust": 28},
            decision_provider="jev",
            decision_probability=0.87,
            decision_runs=3,
            decision_threshold=0.6,
            selection_method="jev-fallback",
            candidates_ranked=9,
            duration_seconds=214,
            silence_ratio=0.0412,
        )

        MusicDownloader._persist(
            state,
            lock,
            "Ana Gabriel::Tú lo decidiste",
            "downloaded",
            "http://url",
            "/path/file.mp3",
            "abc123",
            tmp_path,
            result=result,
        )

        entry = state["downloads"]["Ana Gabriel::Tú lo decidiste"]
        assert entry["source_title"] == "Ana Gabriel - Tú lo decidiste (official video)"
        assert entry["heuristic_score"] == 88
        assert entry["heuristic_breakdown"] == {
            "title_match": 40,
            "duration": 20,
            "channel_trust": 28,
        }
        assert entry["decision_provider"] == "jev"
        assert entry["decision_probability"] == 0.87
        assert entry["decision_runs"] == 3
        assert entry["selection_method"] == "jev-fallback"
        assert entry["candidates_ranked"] == 9
        assert entry["silence_ratio"] == 0.0412

    def test_replacement_candidate_travels_with_its_verdict(self, tmp_path):
        state = {"downloads": {}}
        result = DownloadResult(
            artist="A",
            song="S",
            status="downloaded",
            source="youtube",
            matched_title="first choice",
            decision_provider="kev",
            decision_probability=0.91,
            selection_method="kev",
        )
        replacement = {
            "webpage_url": "http://replacement",
            "title": "second choice",
            "duration": 200,
            "_source": "bandcamp",
            "_heuristic_score": 71,
            "_composite_score": 64,
            "_score_breakdown": {"title_match": 30},
            "_decision_probability": 0.64,
            "_decision_samples": [0.64, 0.66],
            "_decision_runs": 2,
            "_decision_threshold": 0.6,
        }

        MusicDownloader._adopt_candidate(result, replacement)
        MusicDownloader._persist(
            state, threading.Lock(), "A::S", "downloaded", "http://replacement", None, None, tmp_path, result=result
        )

        entry = state["downloads"]["A::S"]
        assert entry["source_title"] == "second choice"
        assert entry["source"] == "bandcamp"
        assert entry["heuristic_score"] == 71
        assert entry["composite_score"] == 64
        # The decider's verdict for the candidate we actually used, not the
        # verdict of the one that turned out to be unplayable.
        assert entry["decision_probability"] == 0.64
        assert entry["decision_runs"] == 2
        assert entry["fallback_used"] is True


# ===================================================================
# download() — single song
# ===================================================================


class TestDownload:
    def test_successful_download(self, dl, output_dir, spy):
        fake_file = output_dir / "Artist" / "Song.mp3"
        fake_file.parent.mkdir(parents=True, exist_ok=True)
        fake_file.write_bytes(b"\x00" * 60000)

        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(fake_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.check_silence", return_value=(0.0, False, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "downloaded"
        assert result.file_path == fake_file
        assert result.artist == "Artist"
        assert result.song == "Song"
        assert result.duration_seconds == 200
        assert any(c[0] == "on_download_start" for c in spy.calls)

    def test_musicbrainz_is_fetched_once(self, config, spy, output_dir):
        downloader = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            musicbrainz=True,
        )
        downloaded_file = output_dir / "Artist" / "Song.mp3"
        downloaded_file.parent.mkdir(parents=True)
        downloaded_file.write_bytes(b"\x00" * 60000)
        fake_search, fake_select = _mock_search_returns_one()
        metadata = {"album": "Album", "year": "2026", "genre": "Rock"}

        with (
            patch("ytdl_core.core.fetch_musicbrainz", return_value=metadata) as fetch,
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(downloaded_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = downloader.download("Artist", "Song", output_dir)

        assert result.status == "downloaded"
        assert result.musicbrainz_enriched is True
        fetch.assert_called_once_with("Artist", "Song")

    def test_musicbrainz_no_match_emits_event(self, config, spy, output_dir):
        downloader = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            musicbrainz=True,
        )
        downloaded_file = output_dir / "Artist" / "Song.mp3"
        downloaded_file.parent.mkdir(parents=True)
        downloaded_file.write_bytes(b"\x00" * 60000)
        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.fetch_musicbrainz", return_value=None),
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(downloaded_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = downloader.download("Artist", "Song", output_dir)

        result_events = [call for call in spy.calls if call[0] == "on_musicbrainz_result"]
        assert result.status == "downloaded"
        assert result_events[0][1][2] is False

    def test_search_failure(self, dl, output_dir, spy):
        def fake_search(artist, song, sources, opts, **kwargs):
            return []

        def fake_select(results, *args, **kwargs):
            return None, []

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "failed"
        assert "No valid result" in result.reason
        assert any(c[0] == "on_search_failed" for c in spy.calls)

    @pytest.mark.parametrize("provider_error", [None, "local server timed out"])
    def test_decider_abstention_or_error_leaves_the_song_pending(
        self, config, spy, output_dir, provider_error
    ):
        candidate = _fake_search_result(score=180)
        vetoed = dict(candidate, _heuristic_score=180, _decision_eligible=False)
        classifier = MagicMock()
        classifier.select.return_value = (None, [(vetoed, 0, {})])
        if provider_error:
            classifier.select.side_effect = JevEvaluationError(provider_error)
        downloader = MusicDownloader(
            config=config, events=spy, delay=(0, 0), workers=1, use_decider=True,
            decider_classifier=classifier,
        )
        with (
            patch("ytdl_core.core.search_all_sources", return_value=[candidate]),
            patch("ytdl_core.core.execute_download") as download,
        ):
            result = downloader.download("Artist", "Song", output_dir)

        download.assert_not_called()
        assert result.status == "failed"
        assert result.selection_method == "decider"
        assert result.decision_needs_review is (provider_error is None)
        assert (provider_error or "review required") in result.reason
        assert result.url is None
        assert not any(call[0] == "on_search_failed" for call in spy.calls)

    def test_decider_abstention_still_allows_explicit_candidate_selection(
        self, config, spy, output_dir
    ):
        candidate = _fake_search_result(score=180)
        classifier = MagicMock()
        classifier.select.return_value = (None, [(candidate, 0, {})])
        spy.selector_fn = MagicMock(return_value=candidate)
        downloader = MusicDownloader(
            config=config, events=spy, delay=(0, 0), workers=1, use_decider=True,
            decider_classifier=classifier, skip_fingerprint=True, no_silence_check=True,
        )
        target = output_dir / "chosen.mp3"
        target.write_bytes(b"audio")
        with (
            patch("ytdl_core.core.search_all_sources", return_value=[candidate]),
            patch("ytdl_core.core.execute_download", return_value=(target, "")) as download,
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
        ):
            result = downloader.download("Artist", "Song", output_dir)

        spy.selector_fn.assert_called_once()
        download.assert_called_once()
        assert result.status == "downloaded"
        assert result.reason is None

    def test_jev_below_threshold_uses_heuristic_fallback(self, config, spy, output_dir):
        candidate = _fake_search_result()
        ranked = [(candidate, 74, {"decision_probability": 74})]
        classifier = MagicMock()
        classifier.select.return_value = (None, ranked)
        jev_dl = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            use_jev=True,
            decision_runs=3,
            jev_classifier=classifier,
        )
        result = DownloadResult(artist="Artist", song="Song")
        state = {"downloads": {}}

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[candidate]),
            patch(
                "ytdl_core.core.select_best_result",
                return_value=(candidate, [(candidate, 80, {"base_match": 80})]),
            ),
        ):
            best, reported, _ = jev_dl._search_and_select(
                "Artist",
                "Song",
                output_dir,
                state,
                threading.Lock(),
                "Artist::Song",
                result,
                threading.Event(),
                None,
            )

        assert best is candidate
        assert reported == ranked
        assert result.selection_method == "jev-fallback"
        assert classifier.select.call_args.kwargs["runs"] == 3
        assert any(call[0] == "on_warn" and "fallback" in str(call) for call in spy.calls)

    def test_download_preserves_fallback_selection_method(self, config, spy, output_dir):
        candidate = _fake_search_result(score=80)
        decided = dict(candidate)
        decided.update(
            {
                "_heuristic_score": 80,
                "_decision_probability": 0.4,
                "_decision_runs": 1,
            }
        )
        ranked = [(decided, 40, {"decision_probability": 40})]
        classifier = MagicMock()
        classifier.select.return_value = (None, ranked)
        downloader = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            use_jev=True,
            jev_classifier=classifier,
        )
        downloaded_file = output_dir / "Artist" / "Song.mp3"
        downloaded_file.parent.mkdir(parents=True, exist_ok=True)
        downloaded_file.write_bytes(b"\x00" * 60000)
        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch(
                "ytdl_core.core.execute_download",
                return_value=(downloaded_file, ""),
            ),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = downloader.download("Artist", "Song", output_dir)

        assert result.status == "downloaded"
        assert result.selection_method == "jev-fallback"

    def test_decision_provider_error_uses_heuristic_fallback(self, config, spy, output_dir):
        candidate = _fake_search_result()
        classifier = MagicMock()
        classifier.select.side_effect = JevEvaluationError("Kev server is unavailable")
        jev_dl = MusicDownloader(
            config=config,
            events=spy,
            workers=1,
            use_jev=True,
            jev_classifier=classifier,
        )
        result = DownloadResult(artist="Artist", song="Song")

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[candidate]),
            patch(
                "ytdl_core.core.select_best_result",
                return_value=(candidate, [(candidate, 80, {"base_match": 80})]),
            ),
        ):
            best, _, _ = jev_dl._search_and_select(
                "Artist",
                "Song",
                output_dir,
                {"downloads": {}},
                threading.Lock(),
                "Artist::Song",
                result,
                threading.Event(),
                None,
            )

        assert best is candidate
        assert result.selection_method == "jev-fallback"

    def test_low_heuristic_candidate_does_not_use_fallback(self, config, spy, output_dir):
        candidate = _fake_search_result(score=60)
        decided = dict(candidate)
        decided.update({"_heuristic_score": 60, "_decision_probability": 0.1})
        classifier = MagicMock()
        classifier.select.return_value = (None, [(decided, 10, {})])
        downloader = MusicDownloader(
            config=config,
            events=spy,
            workers=1,
            use_jev=True,
            jev_classifier=classifier,
        )
        result = DownloadResult(artist="Artist", song="Song")

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[candidate]),
            patch(
                "ytdl_core.core.select_best_result",
                return_value=(None, [(candidate, 60, {})]),
            ),
        ):
            best, _, _ = downloader._search_and_select(
                "Artist",
                "Song",
                output_dir,
                {"downloads": {}},
                threading.Lock(),
                "Artist::Song",
                result,
                threading.Event(),
                None,
            )

        assert best is None
        assert "no valid heuristic candidate" in result.reason

    def test_eligible_candidate_beats_a_vetoed_one_for_fallback(self, config, spy, output_dir):
        """The model's veto holds even against a much stronger heuristic score."""
        cover = _fake_search_result(score=90)
        cover["title"] = "Artist - Song (Cover)"
        weak = _fake_search_result(score=75)
        weak["title"] = "Artist - Song (Alternate Take)"
        vetoed = dict(cover)
        vetoed.update(
            {
                "_heuristic_score": 90,
                "_decision_eligible": False,
                "_decision_failed_gates": ["origin"],
                "_decision_probability": 0.0,
            }
        )
        eligible = dict(weak)
        eligible.update({"_heuristic_score": 75, "_decision_eligible": True})
        classifier = MagicMock()
        classifier.select.return_value = (None, [(vetoed, 0, {}), (eligible, 75, {})])
        downloader = MusicDownloader(
            config=config,
            events=spy,
            workers=1,
            use_jev=True,
            jev_classifier=classifier,
        )
        result = DownloadResult(artist="Artist", song="Song")

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[cover, weak]),
            patch(
                "ytdl_core.core.select_best_result",
                return_value=(cover, [(cover, 90, {}), (weak, 75, {})]),
            ),
        ):
            best, _, _ = downloader._search_and_select(
                "Artist",
                "Song",
                output_dir,
                {"downloads": {}},
                threading.Lock(),
                "Artist::Song",
                result,
                threading.Event(),
                None,
            )

        assert best is eligible
        assert result.selection_method == "jev-fallback"

    def test_vetoed_candidate_requires_review_when_nothing_else_is_eligible(
        self, config, spy, output_dir
    ):
        """Explicit vetoes survive heuristic fallback."""
        cover = _fake_search_result(score=90)
        cover["title"] = "Artist - Song (Cover)"
        vetoed = dict(cover)
        vetoed.update(
            {
                "_heuristic_score": 90,
                "_decision_eligible": False,
                "_decision_failed_gates": ["origin"],
                "_decision_probability": 0.0,
            }
        )
        classifier = MagicMock()
        classifier.select.return_value = (None, [(vetoed, 0, {})])
        downloader = MusicDownloader(
            config=config,
            events=spy,
            workers=1,
            use_jev=True,
            jev_classifier=classifier,
        )
        result = DownloadResult(artist="Artist", song="Song")

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[cover]),
            patch(
                "ytdl_core.core.select_best_result",
                return_value=(cover, [(cover, 90, {})]),
            ),
        ):
            best, _, _ = downloader._search_and_select(
                "Artist",
                "Song",
                output_dir,
                {"downloads": {}},
                threading.Lock(),
                "Artist::Song",
                result,
                threading.Event(),
                None,
            )

        assert best is None
        assert result.decision_needs_review
        warnings = [str(call) for call in spy.calls if call[0] == "on_warn"]
        assert any("rejected on origin" in message for message in warnings)

    def test_rejection_reason_names_the_failed_gate(self, config, spy, output_dir):
        candidate = _fake_search_result(score=20)
        vetoed = dict(candidate)
        vetoed.update(
            {
                "_heuristic_score": 20,
                "_decision_eligible": False,
                "_decision_failed_gates": ["origin", "identity"],
                "_decision_probability": 0.0,
            }
        )
        classifier = MagicMock()
        classifier.select.return_value = (None, [(vetoed, 0, {})])
        downloader = MusicDownloader(
            config=config,
            events=spy,
            workers=1,
            use_jev=True,
            jev_classifier=classifier,
        )
        result = DownloadResult(artist="Artist", song="Song")

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[candidate]),
            patch(
                "ytdl_core.core.select_best_result",
                return_value=(candidate, [(candidate, 20, {})]),
            ),
        ):
            best, _, _ = downloader._search_and_select(
                "Artist",
                "Song",
                output_dir,
                {"downloads": {}},
                threading.Lock(),
                "Artist::Song",
                result,
                threading.Event(),
                None,
            )

        assert best is None
        assert "rejected on origin/identity" in result.reason

    def test_rejection_reason_names_instability(self, config, spy, output_dir):
        candidate = _fake_search_result(score=20)
        unstable = dict(candidate)
        unstable.update(
            {
                "_heuristic_score": 20,
                "_decision_eligible": True,
                "_decision_stable": False,
                "_decision_spread": 0.31,
                "_decision_probability": 0.5,
            }
        )
        classifier = MagicMock()
        classifier.select.return_value = (None, [(unstable, 50, {})])
        downloader = MusicDownloader(
            config=config,
            events=spy,
            workers=1,
            use_jev=True,
            jev_classifier=classifier,
        )
        result = DownloadResult(artist="Artist", song="Song")

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[candidate]),
            patch(
                "ytdl_core.core.select_best_result",
                return_value=(candidate, [(candidate, 20, {})]),
            ),
        ):
            best, _, _ = downloader._search_and_select(
                "Artist",
                "Song",
                output_dir,
                {"downloads": {}},
                threading.Lock(),
                "Artist::Song",
                result,
                threading.Event(),
                None,
            )

        assert best is None
        assert "unstable across runs" in result.reason

    def test_candidate_just_above_threshold_needs_review(self, config, spy, output_dir):
        candidate = _fake_search_result()
        decided = dict(candidate)
        decided.update(
            {
                "_heuristic_score": 80,
                "_decision_eligible": True,
                "_decision_stable": True,
                "_decision_probability": 0.62,
                "_decision_threshold": 0.60,
                "_decision_runs": 1,
                "_decision_dimensions": {"identity": 0.95, "studio": 0.66},
            }
        )
        classifier = MagicMock()
        classifier.select.return_value = (decided, [(decided, 62, {})])
        downloader = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            use_jev=True,
            jev_classifier=classifier,
        )
        downloaded_file = output_dir / "Artist" / "Song.mp3"
        downloaded_file.parent.mkdir(parents=True, exist_ok=True)
        downloaded_file.write_bytes(b"\x00" * 60000)
        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch(
                "ytdl_core.core.execute_download",
                return_value=(downloaded_file, ""),
            ),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = downloader.download("Artist", "Song", output_dir)

        assert result.status == "downloaded"
        assert result.decision_needs_review is True
        assert result.decision_dimensions["studio"] == 0.66

    def test_confident_selection_does_not_need_review(self, config, spy, output_dir):
        candidate = _fake_search_result()
        decided = dict(candidate)
        decided.update(
            {
                "_heuristic_score": 80,
                "_decision_eligible": True,
                "_decision_stable": True,
                "_decision_probability": 0.91,
                "_decision_threshold": 0.60,
                "_decision_runs": 1,
                "_decision_dimensions": {"identity": 0.99, "studio": 0.94},
                "_decision_confidence": 0.88,
            }
        )
        classifier = MagicMock()
        classifier.select.return_value = (decided, [(decided, 91, {})])
        downloader = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            use_jev=True,
            jev_classifier=classifier,
        )
        downloaded_file = output_dir / "Artist" / "Song.mp3"
        downloaded_file.parent.mkdir(parents=True, exist_ok=True)
        downloaded_file.write_bytes(b"\x00" * 60000)
        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch(
                "ytdl_core.core.execute_download",
                return_value=(downloaded_file, ""),
            ),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = downloader.download("Artist", "Song", output_dir)

        assert result.status == "downloaded"
        assert result.decision_needs_review is False
        assert result.decision_confidence == 0.88

    def test_skip_existing_with_matching_md5(self, dl, output_dir, spy):
        fake_file = output_dir / "Artist" / "Song.mp3"
        fake_file.parent.mkdir(parents=True, exist_ok=True)
        fake_file.write_bytes(b"\x00" * 60000)

        from ytdl_core.utils import compute_md5

        md5 = compute_md5(fake_file)

        state = {
            "downloads": {
                "Artist::Song": {"status": "downloaded", "md5": md5},
            }
        }

        with (
            patch("ytdl_core.core.load_state", return_value=state),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir, skip_existing=True)

        assert result.status == "skipped"
        assert result.md5 == md5
        assert any(c[0] == "on_skip_existing" for c in spy.calls)

    def test_skip_existing_migrates_legacy_file(self, dl, output_dir, spy):
        from ytdl_core.utils import compute_md5

        legacy_file = output_dir / "Artist" / "Song.mp3.mp3"
        legacy_file.parent.mkdir(parents=True, exist_ok=True)
        legacy_file.write_bytes(b"\x00" * 60000)
        target_file = output_dir / "Artist" / "Song.mp3"
        state = {
            "downloads": {
                "Artist::Song": {
                    "status": "downloaded",
                    "md5": compute_md5(legacy_file),
                }
            }
        }

        with (
            patch("ytdl_core.core.load_state", return_value=state),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir, skip_existing=True)

        assert result.status == "skipped"
        assert result.file_path == target_file
        assert not legacy_file.exists()

    def test_skip_existing_md5_mismatch_triggers_redownload(self, dl, output_dir, spy):
        fake_file = output_dir / "Artist" / "Song.mp3"
        fake_file.parent.mkdir(parents=True, exist_ok=True)
        fake_file.write_bytes(b"\x00" * 60000)

        state = {
            "downloads": {
                "Artist::Song": {"status": "downloaded", "md5": "wrong_md5"},
            }
        }

        new_file = output_dir / "Artist" / "Song.mp3"
        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.load_state", return_value=state),
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(new_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.check_silence", return_value=(0.0, False, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir, skip_existing=True)

        assert result.status == "downloaded"
        assert any(c[0] == "on_md5_mismatch" for c in spy.calls)

    def test_download_failure_propagates_error(self, dl, output_dir, spy):
        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(None, "network error")),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "failed"
        assert "network error" in result.reason
        assert any(c[0] == "on_download_failed" for c in spy.calls)

    def test_user_skip_via_selector(self, dl, output_dir, spy):
        dl.events.selector_fn = lambda a, s, ranked: None

        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "skipped"
        assert "User skipped" in result.reason

    def test_user_confirm_rejects(self, dl, output_dir, spy):
        dl.events.confirm_fn = lambda a, s, best: False

        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "skipped"
        assert "User skipped" in result.reason

    def test_user_confirm_accepts(self, dl, output_dir, spy):
        dl.events.confirm_fn = lambda a, s, best: True

        fake_file = output_dir / "Artist" / "Song.mp3"
        fake_file.parent.mkdir(parents=True, exist_ok=True)
        fake_file.write_bytes(b"\x00" * 60000)

        fake_search, fake_select = _mock_search_returns_one()

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(fake_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.check_silence", return_value=(0.0, False, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "downloaded"

    def test_duration_check_failure(self, dl, output_dir, spy):
        fake_search, fake_select = _mock_search_returns_one()
        fake_dl_file = output_dir / "Artist" / "Song.mp3"
        fake_dl_file.parent.mkdir(parents=True, exist_ok=True)
        fake_dl_file.write_bytes(b"\x00" * 60000)

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(fake_dl_file, "")),
            patch(
                "ytdl_core.core.check_duration",
                return_value=(False, 50, "Duration discrepancy 80%"),
            ),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "failed"
        assert "Duration discrepancy" in result.reason

    def test_silence_check_failure(self, tmp_path, spy, config):
        """Silence check triggers when no_silence_check=False."""
        dl_no_silence = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=False,
            skip_fingerprint=True,
        )
        out = tmp_path / "dl"
        out.mkdir()

        fake_search, fake_select = _mock_search_returns_one()
        fake_dl_file = out / "Artist" / "Song.mp3"
        fake_dl_file.parent.mkdir(parents=True, exist_ok=True)
        fake_dl_file.write_bytes(b"\x00" * 60000)

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(fake_dl_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch(
                "ytdl_core.core.check_silence",
                return_value=(0.5, True, "Excessive silence (50.0%)"),
            ),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl_no_silence.download("Artist", "Song", out)

        assert result.status == "failed"
        assert "silence" in result.reason.lower()

    def test_silence_check_skipped_when_disabled(self, dl, output_dir, spy):
        """When no_silence_check=True, check_silence is never called."""
        fake_search, fake_select = _mock_search_returns_one()
        fake_dl_file = output_dir / "Artist" / "Song.mp3"
        fake_dl_file.parent.mkdir(parents=True, exist_ok=True)
        fake_dl_file.write_bytes(b"\x00" * 60000)

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(fake_dl_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.check_silence") as mock_silence,
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        mock_silence.assert_not_called()
        assert result.status == "downloaded"

    def test_metadata_embed_failure(self, dl, output_dir, spy):
        fake_search, fake_select = _mock_search_returns_one()
        fake_dl_file = output_dir / "Artist" / "Song.mp3"
        fake_dl_file.parent.mkdir(parents=True, exist_ok=True)
        fake_dl_file.write_bytes(b"\x00" * 60000)

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(fake_dl_file, "")),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.check_silence", return_value=(0.0, False, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=False),
            patch("ytdl_core.core.apply_delay"),
        ):
            result = dl.download("Artist", "Song", output_dir)

        assert result.status == "failed"
        assert "Metadata integrity" in result.reason

    def test_stop_event_skips(self, dl, output_dir, spy):
        # Pre-set a stop event by using _process_song directly
        state = {"downloads": {}}
        stop = threading.Event()
        stop.set()

        result = dl._process_song(
            "Artist",
            "Song",
            output_dir,
            "mp3",
            "192",
            False,
            state,
            threading.Lock(),
            stop,
            set(),
            threading.Lock(),
            {"Artist": 1},
        )
        assert result.status == "skipped"
        assert result.reason == "Interrupted"


# ===================================================================
# download_batch()
# ===================================================================


class TestDownloadBatch:
    def test_empty_songs(self, dl, output_dir, spy):
        results = dl.download_batch({}, output_dir)
        assert results == []
        assert any(c[0] == "on_session_start" for c in spy.calls)
        assert any(c[0] == "on_session_complete" for c in spy.calls)

    def test_multiple_songs(self, dl, output_dir, spy):
        songs = {"Artist": ["Song1", "Song2"]}

        def fake_search(artist, song, sources, opts, **kwargs):
            return [_fake_search_result(title=f"{artist} - {song}")]

        def fake_select(
            results, artist, song, mb_dur, config, console, lock, min_d, max_d, threshold, *a, **kw
        ):
            r = results[0]
            return r, [(r, r["_composite_score"], r["_score_breakdown"])]

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch(
                "ytdl_core.core.execute_download",
                side_effect=lambda *a, **k: (lambda p: (p, ""))(output_dir / "tmp.mp3"),
            ),
            patch("ytdl_core.core.check_duration", return_value=(True, 200, None)),
            patch("ytdl_core.core.check_silence", return_value=(0.0, False, None)),
            patch("ytdl_core.core.embed_and_verify", return_value=True),
            patch("ytdl_core.core.apply_delay"),
        ):
            # Create the fake files that execute_download would return
            for s in ["Song1", "Song2"]:
                f = output_dir / "Artist" / f"{s}.mp3"
                f.parent.mkdir(parents=True, exist_ok=True)
                f.write_bytes(b"\x00" * 60000)

            def fake_exec(
                url,
                output_dir,
                fmt,
                quality,
                artist,
                song,
                events,
                config,
                stop,
                state,
                state_lock,
                cb,
                cf,
                proxy,
                timings,
            ):
                timings["transfer"] = 12.5
                f = output_dir / "Artist" / f"{song}.mp3"
                return f, ""

            with patch("ytdl_core.core.execute_download", side_effect=fake_exec):
                results = dl.download_batch(songs, output_dir)

        assert len(results) == 2
        assert all(r.stage_ms.get("transfer") == 12.5 for r in results)
        statuses = [r.status for r in results]
        assert all(s == "downloaded" for s in statuses)

    def test_batch_with_report_formats(self, dl, output_dir, spy):
        with patch("ytdl_core.core.export_report") as mock_export:
            dl.download_batch({}, output_dir, report_formats=["json", "csv"])
            # export_report is called even with empty results list
            mock_export.assert_called_once()

    def test_batch_state_persisted(self, dl, output_dir, spy):
        songs = {"Artist": ["Song1"]}

        with (
            patch("ytdl_core.core.search_all_sources", return_value=[]),
            patch("ytdl_core.core.select_best_result", return_value=(None, [])),
            patch("ytdl_core.core.apply_delay"),
        ):
            results = dl.download_batch(songs, output_dir)

        assert results[0].status == "failed"
        # State should have been persisted with failed status
        state = json.loads((output_dir / ".download_state.json").read_text())
        assert state["downloads"]["Artist::Song1"]["status"] == "failed"


# ===================================================================
# download_url()
# ===================================================================


class TestDownloadUrl:
    def test_scan_failure(self, dl, output_dir, spy):
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.side_effect = RuntimeError("network error")

            dl.download_url("http://example.com/playlist", output_dir)

        assert any(c[0] == "on_download_failed" for c in spy.calls)

    def test_results_api_returns_failures(self, dl, output_dir, spy):
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.side_effect = [
                {
                    "entries": [
                        {
                            "title": "Artist - Song",
                            "uploader": "Channel",
                            "duration": 200,
                            "webpage_url": "http://example.com/1",
                        }
                    ]
                },
                RuntimeError("network error"),
            ]

            results = dl.download_url_results(
                "http://example.com/playlist",
                output_dir,
            )

        assert len(results) == 1
        assert results[0].status == "failed"
        assert "network error" in results[0].reason

    def test_no_entries(self, dl, output_dir, spy):
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = None

            dl.download_url("http://example.com/video", output_dir)

        # Should not crash, no session start
        assert not any(c[0] == "on_session_start" for c in spy.calls)

    def test_filters_live_streams(self, dl, output_dir, spy):
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "entries": [
                    {
                        "title": "Live Stream",
                        "uploader": "Channel",
                        "is_live": True,
                        "duration": 200,
                        "webpage_url": "http://example.com/live",
                    },
                ]
            }

            dl.download_url("http://example.com/playlist", output_dir)

        assert any("live" in str(c) for c in spy.calls)

    def test_match_title_filter(self, dl, output_dir, spy):
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "entries": [
                    {
                        "title": "Artist - Song",
                        "uploader": "Channel",
                        "duration": 200,
                        "webpage_url": "http://example.com/1",
                    },
                    {
                        "title": "Artist - Other",
                        "uploader": "Channel",
                        "duration": 200,
                        "webpage_url": "http://example.com/2",
                    },
                ]
            }

            dl.download_url("http://example.com/playlist", output_dir, match_title="Song")

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        skipped = [c for c in warns if "no match" in str(c)]
        assert len(skipped) >= 1

    def test_reject_title_filter(self, dl, output_dir, spy):
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "entries": [
                    {
                        "title": "Artist - Song",
                        "uploader": "Channel",
                        "duration": 200,
                        "webpage_url": "http://example.com/1",
                    },
                    {
                        "title": "Artist - Remix",
                        "uploader": "Channel",
                        "duration": 200,
                        "webpage_url": "http://example.com/2",
                    },
                ]
            }

            dl.download_url("http://example.com/playlist", output_dir, reject_title="Remix")

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        rejected = [c for c in warns if "rejected" in str(c)]
        assert len(rejected) >= 1

    def test_duration_too_short_skipped(self, dl, output_dir, spy):
        dl.min_duration = 100
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "entries": [
                    {
                        "title": "Short Song",
                        "uploader": "Channel",
                        "duration": 10,
                        "webpage_url": "http://example.com/short",
                    },
                ]
            }

            dl.download_url("http://example.com/playlist", output_dir)

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        short_skipped = [c for c in warns if "too short" in str(c)]
        assert len(short_skipped) >= 1

    def test_single_video_ignores_default_max_duration(self, dl, output_dir, spy):
        """A lone --url video is downloaded even when it exceeds the default cap."""
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "title": "Long Episode",
                "uploader": "Channel",
                "duration": 9128,
                "webpage_url": "http://example.com/long",
            }

            dl.download_url("http://example.com/video", output_dir)

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        assert not [c for c in warns if "too long" in str(c)]
        assert any(c[0] == "on_session_start" for c in spy.calls)

    def test_single_video_matching_the_requested_url_is_kept(self, dl, output_dir, spy):
        """A single video whose webpage_url equals the input URL is still downloaded."""
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "title": "Episode",
                "uploader": "Channel",
                "duration": 200,
                "webpage_url": "http://example.com/video",
            }

            dl.download_url("http://example.com/video", output_dir)

        assert any(c[0] == "on_download_start" for c in spy.calls)
        assert not [c for c in spy.calls if c[0] == "on_warn" and "No suitable URLs" in str(c)]

    def test_single_video_respects_explicit_max_duration(self, output_dir, spy, config):
        dl = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            max_duration=600,
        )
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "title": "Long Episode",
                "uploader": "Channel",
                "duration": 9128,
                "webpage_url": "http://example.com/long",
            }

            dl.download_url("http://example.com/video", output_dir)

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        assert [c for c in warns if "too long" in str(c)]

    def test_single_video_ignores_default_min_duration(self, dl, output_dir, spy):
        """A lone --url clip is downloaded even when it is shorter than the default floor."""
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "title": "Short Clip",
                "uploader": "Channel",
                "duration": 22,
                "webpage_url": "http://example.com/clip",
            }

            dl.download_url("http://example.com/video", output_dir)

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        assert not [c for c in warns if "too short" in str(c)]
        assert any(c[0] == "on_download_start" for c in spy.calls)

    def test_single_video_respects_explicit_min_duration(self, output_dir, spy, config):
        dl = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            min_duration=600,
        )
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "title": "Short Clip",
                "uploader": "Channel",
                "duration": 22,
                "webpage_url": "http://example.com/clip",
            }

            dl.download_url("http://example.com/video", output_dir)

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        assert [c for c in warns if "too short" in str(c)]

    def test_playlist_warns_how_to_remove_duration_limits(self, dl, output_dir, spy):
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "entries": [
                    {
                        "title": "Track",
                        "uploader": "Channel",
                        "duration": 200,
                        "webpage_url": "http://example.com/1",
                    }
                ]
            }

            dl.download_url("http://example.com/playlist", output_dir)

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        assert [c for c in warns if "--max-duration 0" in str(c)]
        assert [c for c in warns if "--min-duration 0" in str(c)]

    def test_playlist_omits_hints_for_explicit_limits(self, output_dir, spy, config):
        dl = MusicDownloader(
            config=config,
            events=spy,
            delay=(0, 0),
            workers=1,
            no_silence_check=True,
            skip_fingerprint=True,
            max_duration=600,
            min_duration=120,
        )
        with patch("ytdl_core.core.yt_dlp.YoutubeDL") as MockYDL:
            instance = MockYDL.return_value.__enter__.return_value
            instance.extract_info.return_value = {
                "entries": [
                    {
                        "title": "Track",
                        "uploader": "Channel",
                        "duration": 200,
                        "webpage_url": "http://example.com/1",
                    }
                ]
            }

            dl.download_url("http://example.com/playlist", output_dir)

        warns = [c for c in spy.calls if c[0] == "on_warn"]
        assert not [c for c in warns if "Playlist/channel" in str(c)]


# ===================================================================
# verify_library()
# ===================================================================


class TestFingerprintGate:
    """The skip threshold is calibrated on the heuristic's 0-165 scale.

    With a decision model running, `_composite_score` holds a probability x100
    instead, so a gate that read that field meant something different in the two
    modes -- and reported a skip reason that did not match the number shown.
    """

    def _check(self, dl, entry):
        result = DownloadResult(
            artist="Artist",
            song="Song",
            heuristic_score=entry.get("_heuristic_score", 0),
            composite_score=entry.get("_composite_score", 0),
        )
        with patch("ytdl_core.core.download_partial", return_value=None) as partial:
            _, _, _, label = dl._fingerprint_check(
                "Artist", "Song", "http://x", Path("."), entry, [], result
            )
        return partial.called, label

    def _dl(self, config, spy, **kwargs):
        dl = MusicDownloader(
            config=config,
            events=spy,
            workers=1,
            acoustid_key="KEY",
            **kwargs,
        )
        # fpcalc presence is probed from PATH at construction; the gate under
        # test is the score comparison, not the binary lookup.
        dl.fpcalc_available = True
        return dl

    def test_high_heuristic_score_skips_the_partial_download(self, config, spy):
        dl = self._dl(config, spy)
        called, label = self._check(dl, {"_heuristic_score": 165, "_composite_score": 88})

        assert called is False
        assert "heuristic 165" in label

    def test_gate_ignores_the_decision_probability(self, config, spy):
        """A 40% decision probability is NOT the heuristic's 40/165.

        Reading the wrong field made a weak decision look like a weak heuristic
        score and triggered an unnecessary 90-second partial download.
        """
        dl = self._dl(config, spy)
        called, label = self._check(dl, {"_heuristic_score": 165, "_composite_score": 40})

        assert called is False
        assert "skipped" in label

    def test_weak_heuristic_score_still_fingerprints(self, config, spy):
        dl = self._dl(config, spy)
        called, _ = self._check(dl, {"_heuristic_score": 45, "_composite_score": 95})

        assert called is True

    def test_forced_fingerprint_overrides_a_high_score(self, config, spy):
        dl = self._dl(config, spy, force_fingerprint=True)
        called, _ = self._check(dl, {"_heuristic_score": 165, "_composite_score": 95})

        assert called is True

    def test_required_fingerprint_overrides_a_high_score(self, config, spy):
        dl = self._dl(config, spy, require_fingerprint=True)
        called, _ = self._check(dl, {"_heuristic_score": 165, "_composite_score": 95})

        assert called is True

    def test_positive_fingerprint_does_not_trigger_an_alternate(self, config, spy, output_dir):
        dl = self._dl(config, spy, require_fingerprint=True)
        candidate = _fake_search_result()
        verdict = (True, 0.96, "Song", "verified")
        with (
            patch.object(dl._fingerprint_cache, "get", return_value=None),
            patch.object(dl._fingerprint_cache, "coalesce", return_value=False),
            patch.object(dl, "_fingerprint_one", return_value=verdict),
            patch.object(dl, "_try_next_fp") as alternate,
        ):
            actual = dl._fingerprint_check(
                "Artist", "Song", candidate["url"], output_dir, candidate,
                [(candidate, 80, {})], DownloadResult("Artist", "Song"),
            )
        assert actual == verdict
        alternate.assert_not_called()


class TestVerifyLibrary:
    def test_delegates_to_verifier(self, dl, output_dir, spy):
        with patch("ytdl_core.core._verify_library") as mock_verify:
            mock_verify.return_value = [
                DownloadResult(artist="A", song="S", status="verified"),
            ]

            results = dl.verify_library({"A": ["S"]}, output_dir)

        assert len(results) == 1
        assert results[0].status == "verified"
        mock_verify.assert_called_once()

    def test_empty_songs(self, dl, output_dir, spy):
        results = dl.verify_library({}, output_dir)
        assert results == []


# ===================================================================
# Event callbacks coverage
# ===================================================================


class TestEventCallbacks:
    def test_on_session_start_fired(self, dl, output_dir, spy):
        dl.download_batch({}, output_dir)
        start_calls = [c for c in spy.calls if c[0] == "on_session_start"]
        assert len(start_calls) >= 1

    def test_on_session_complete_fired(self, dl, output_dir, spy):
        dl.download_batch({}, output_dir)
        complete_calls = [c for c in spy.calls if c[0] == "on_session_complete"]
        assert len(complete_calls) >= 1

    def test_on_result_fired_per_song(self, dl, output_dir, spy):
        def fake_search(artist, song, sources, opts, **kwargs):
            return [_fake_search_result(title=f"{artist} - {song}")]

        def fake_select(
            results, artist, song, mb_dur, config, console, lock, min_d, max_d, threshold, *a, **kw
        ):
            r = results[0]
            return r, [(r, r["_composite_score"], r["_score_breakdown"])]

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.execute_download", return_value=(None, "fail")),
            patch("ytdl_core.core.apply_delay"),
        ):
            dl.download_batch({"Artist": ["Song1", "Song2"]}, output_dir)

        result_calls = [c for c in spy.calls if c[0] == "on_result"]
        assert len(result_calls) == 2

    def test_on_search_start_fired(self, dl, output_dir, spy):
        def fake_search(artist, song, sources, opts, **kwargs):
            return []

        def fake_select(results, *a, **kw):
            return None, []

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.apply_delay"),
        ):
            dl.download("Artist", "Song", output_dir)

        search_calls = [c for c in spy.calls if c[0] == "on_search_start"]
        assert len(search_calls) >= 1

    def test_on_artist_start_fired(self, dl, output_dir, spy):
        def fake_search(artist, song, sources, opts, **kwargs):
            return []

        def fake_select(results, *a, **kw):
            return None, []

        with (
            patch("ytdl_core.core.search_all_sources", fake_search),
            patch("ytdl_core.core.select_best_result", fake_select),
            patch("ytdl_core.core.apply_delay"),
        ):
            dl.download("Artist", "Song", output_dir)

        artist_calls = [c for c in spy.calls if c[0] == "on_artist_start"]
        assert len(artist_calls) >= 1
        assert artist_calls[0][1][0] == "Artist"
