"""A specific release must survive input, selection and recovery."""

import json
from threading import Event, Lock
from types import SimpleNamespace

import pytest

from ytdl_core.cli.dry_run import preview_search
from ytdl_core.cli.inputs import parse_song_list, read_song_list
from ytdl_core.cli.tui_session import History
from ytdl_core.config import Config
from ytdl_core.core import MusicDownloader
from ytdl_core.matching import media_id, rule_key
from ytdl_core.playlist import merge_recordings
from ytdl_core.reports import update_json_file
from ytdl_core.result import DownloadResult
from ytdl_core.retry_queue import read_retry_queue, record_retry_queue
from ytdl_core.search import select_best_result


def test_witt_pin_in_preview_and_unavailable_id(monkeypatch):
    from ytdl_core.cli.arg_parser import parse_args

    artist, song = "Marcos Witt", "De Gloria En Gloria"
    args = parse_args(["--dry-run", "--data", "{}", "--sources", "youtube", "--no-cache"])
    config = Config()
    config.SELECTION_RULES = {rule_key(artist, song): {"reject": ["youtube:0O2XfbxNIPc"]}}
    upload = {
        "id": "E_ryat31qT8", "title": song, "duration": 253, "channel": artist, "_source": "youtube"
    }
    _, recordings = parse_song_list({artist: [
        {"title": song, "album": "Tú y Yo (En Vivo)", "youtube_id": upload["id"]}
    ]})
    merge_recordings(config.SELECTION_RULES, recordings)
    requested = []

    def lookup(id_, _config):
        requested.append(id_)
        return upload

    monkeypatch.setattr("ytdl_core.search._lookup_video", lookup)
    selected, _, _ = preview_search(artist, song, args, config)
    assert media_id(selected) == requested[0] == "E_ryat31qT8"
    assert selected["album"] == "Tú y Yo (En Vivo)"

    wrong = dict(upload, id="0O2XfbxNIPc", title="De Glória em Glória", album="Você e Eu")
    monkeypatch.setattr("ytdl_core.search._lookup_video", lambda *_: wrong)
    selected, ranked, notes = preview_search(artist, song, args, config)
    assert selected is None and not ranked
    assert "E_ryat31qT8" in notes[0]


def test_yaroide_album_and_edition_reject_other_recording():
    artist, song = "Marcos Yaroide", "Que Se Abran Los Cielos"
    album = "Marcos Yaroide 25 (La Trayectoria)"
    config = Config()
    config.SELECTION_RULES = {rule_key(artist, song): {"accept": ["youtube:tEHuY_1dNVs"]}}
    _, recordings = parse_song_list({artist: [
        {"title": song, "album": album, "edition": "La Trayectoria"}
    ]})
    merge_recordings(config.SELECTION_RULES, recordings)
    row = {"title": song, "channel": artist, "artists": [artist], "duration": 210,
           "_source": "ytmusic_album"}
    competing = dict(row, id="tEHuY_1dNVs", album="15 Años Después (Live)", duration=231)
    correct = dict(row, id="example25_1", album=album)
    selected, ranked = select_best_result([competing, correct], artist, song, None, config, None, None)
    assert media_id(selected) == correct["id"]
    assert ranked[-1][0]["_review_reason"] == "unconfirmed_album"
    selected, _ = select_best_result([competing], artist, song, None, config, None, None)
    assert selected is None

    config.SELECTION_RULES[rule_key(artist, song)].pop("album")
    selected, ranked = select_best_result([competing, correct], artist, song, None, config, None, None)
    assert media_id(selected) == correct["id"]
    assert ranked[-1][0]["_review_reason"] == "requested_version_absent"


def test_short_verified_track_respects_explicit_duration_limit():
    artist, song = "Generación 12", "Sea La Luz"
    config = Config()
    merge_recordings(config.SELECTION_RULES, {(artist, song): {"youtube_id": "7NYok1YkGJg"}})
    row = {"id": "7NYok1YkGJg", "title": song, "channel": artist, "duration": 59}
    best, _ = select_best_result([row], artist, song, None, config, None, None)
    assert media_id(best) == "7NYok1YkGJg"
    best, _ = select_best_result([row], artist, song, None, config, None, None, min_duration=60)
    assert best is None


def test_skip_existing_rechecks_previous_edition(tmp_path, monkeypatch):
    artist, song = "Marcos Witt", "De Gloria En Gloria"
    key = f"{artist}::{song}"
    config = Config()
    merge_recordings(config.SELECTION_RULES, {(artist, song): {"youtube_id": "E_ryat31qT8"}})
    downloader = MusicDownloader(config=config, musicbrainz=False)
    existing = {"status": "downloaded", "source": "youtube", "final_candidate_id": "0O2XfbxNIPc"}
    local = tmp_path / artist / f"{song}.mp3"
    local.parent.mkdir()
    local.write_bytes(b"previous recording")
    job = SimpleNamespace(
        artist=artist, song=song, safe_a=artist, safe_s=song, key=key, fmt="mp3",
        seen_lock=Lock(), seen=set(), artist_counts={}, stop_event=Event(),
        state_lock=Lock(), state={"downloads": {key: existing}},
        output_dir=tmp_path, skip_existing=True, result=DownloadResult(artist, song),
    )
    searched = []

    def search(*args, **kwargs):
        searched.append(args[:2])
        return None, [], None

    monkeypatch.setattr(downloader, "_search_and_select", search)
    downloader._stage_select(job)
    assert searched == [(artist, song)]
    existing["final_candidate_id"] = "E_ryat31qT8"
    downloader._stage_select(job)
    assert searched == [(artist, song)]
    assert job.result.status == "skipped"


def test_recording_survives_annotation_resume_and_retry(tmp_path):
    file = tmp_path / "song.json"
    file.write_text(json.dumps({"A": ["B", {"title": "C", "album": "D", "edition": "Live"}]}))
    songs, recordings = read_song_list(file)
    assert songs == {"A": ["B", "C"]}
    config = Config()
    merge_recordings(config.SELECTION_RULES, recordings)
    history = History(tmp_path)
    history.begin([("A", "B"), ("A", "C")], "mp3", rules=config.SELECTION_RULES)
    history.close()
    history = History(tmp_path)
    _, _, pending = history.unfinished()
    assert parse_song_list(pending) == (songs, recordings)
    history.close()

    failed = DownloadResult("A", "C", status="failed")
    record_retry_queue(tmp_path, [failed], rules=config.SELECTION_RULES)
    retry_recordings = {}
    queued, _ = read_retry_queue(tmp_path, recordings=retry_recordings)
    assert queued == {"A": ["C"]}
    assert retry_recordings == recordings
    update_json_file(file, [failed.to_dict()])
    assert read_song_list(file) == (songs, recordings)


@pytest.mark.parametrize("entry", [
    {"title": "C", "youtube_id": "https://youtu.be/7NYok1YkGJg"},
    {"title": "C", "album": []},
    {"title": "C", "edition": " "},
])
def test_invalid_playlist_recording_reports_song(entry):
    with pytest.raises(ValueError, match="A · C"):
        parse_song_list({"A": [entry]})
