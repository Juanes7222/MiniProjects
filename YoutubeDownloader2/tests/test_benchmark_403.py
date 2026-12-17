import json
from collections import Counter
from pathlib import Path
from threading import Event
from types import SimpleNamespace

import pytest

from tools import benchmark_403 as bench


def test_urls_come_from_the_failed_recording(tmp_path):
    video = "7aOsaHsl_PQ"
    queue = [
        dict(artist="Abel", song="Gozo", reason="HTTP Error 403: Forbidden"),
        dict(artist="Abel", song="Otra", reason="No valid result"),
    ]
    state = {
        "Abel::Gozo": dict(
            final_candidate_id=video,
            duration_seconds=237,
            url=f"https://www.youtube.com/watch?v={video}",
        )
    }
    (tmp_path / "retry_queue.json").write_text(json.dumps(dict(items=queue)), encoding="utf8")
    path = tmp_path / ".download_state.json"
    path.write_text(json.dumps(dict(downloads=state)), encoding="utf8")
    assert [row["video"] for row in bench.targets(tmp_path)] == [video]
    state["Abel::Gozo"]["url"] = "https://example.com"
    path.write_text(json.dumps(dict(downloads=state)), encoding="utf8")
    with pytest.raises(ValueError):
        bench.targets(tmp_path)


def test_same_49_recordings_once_per_worker_count():
    widths = [2, 4, 8]
    blocks = list(bench.schedule(range(49), widths))
    assert len(blocks) == 9
    for width in widths:
        rows = [(slot, cohort) for _, slot, w, cohort in blocks if w == width]
        assert sorted(i for i, _ in rows) == [0, 1, 2]
        assert Counter(r for _, cohort in rows for r in cohort) == Counter(range(49))


@pytest.mark.parametrize(
    "error,code,halt",
    [
        ("HTTP Error 403: Forbidden", "http_403", False),
        ("ConnectionResetError(10054, ...)", "connection_reset", False),
        ("HTTP Error 429", "http_429", True),
        ("Sign in to confirm you're not a bot", "rate_limit", True),
        ("timed out", "timeout", False),
    ],
)
def test_attempt_is_private_and_isolated(monkeypatch, error, code, halt):
    dirs = []

    def fake_download(url, folder, fmt, quality, artist, song, events, config, stop, timings):
        assert config.RETRY_ATTEMPTS == 1 and config.YTDLP_DOWNLOAD_RETRIES == 0
        dirs.append(folder)
        (folder / "audio.part").write_bytes(b"partial")
        return None, f"{error} https://example.com/secret"

    monkeypatch.setattr(bench, "execute_download", fake_download)
    stop = Event()
    row = bench.attempt(dict(video="7aOsaHsl_PQ", artist="Abel", song="Gozo"), stop, "192")
    assert row["status"] == code and stop.is_set() == halt
    assert "secret" not in json.dumps(row)
    assert len(dirs) == 1 and not dirs[0].exists()


@pytest.mark.parametrize(
    "exit_code,expected,status", [(0, 237, "ok"), (0, 269, "duration"), (1, 237, "decode_error")]
)
def test_verify_full_duration_and_decode(monkeypatch, exit_code, expected, status):
    result = SimpleNamespace(returncode=exit_code, stdout=b"out_time_us=0\nout_time_us=236940000\n")
    monkeypatch.setattr(bench.subprocess, "run", lambda *a, **kw: result)
    assert bench.verify(Path("audio.mp3"), expected)[0] == status
