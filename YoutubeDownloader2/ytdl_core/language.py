"""Optional, local language evidence. No transcription or upload."""

from __future__ import annotations

import threading
from functools import lru_cache

_lock = threading.Lock()


@lru_cache(maxsize=1)
def _model(directory):
    from faster_whisper import WhisperModel

    return WhisperModel(str(directory), device="cpu", compute_type="int8", local_files_only=True)


def inspect_language(path, directory):
    """Require two disjoint voiced intervals to agree. Music often gives no verdict."""
    import subprocess
    import numpy as np
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    pcm = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-t",
            "240",
            "-ar",
            "16000",
            "-ac",
            "1",
            "-f",
            "f32le",
            "pipe:1",
        ],
        timeout=30,
        capture_output=True,
        check=True,
    )
    audio = np.frombuffer(pcm.stdout, dtype="<f4")
    votes = []
    with _lock:
        model = _model(directory)
        # Select disjoint windows by voiced duration, independent of predicted language.
        windows = []
        for start in range(0, len(audio), 30 * 16000):
            clip = audio[start : start + 30 * 16000]
            if len(clip) < 8 * 16000:
                continue
            intervals = get_speech_timestamps(
                clip,
                vad_options=VadOptions(threshold=0.25, min_silence_duration_ms=500),
                sampling_rate=16000,
            )
            voiced = sum(i["end"] - i["start"] for i in intervals)
            if voiced >= 2 * 16000:
                windows.append((voiced, clip))
        for _, clip in sorted(windows, key=lambda item: item[0], reverse=True)[:2]:
            language, probability, _ = model.detect_language(audio=clip)
            votes.append((language, round(float(probability), 4)))
    verdict = None
    if len(votes) == 2 and votes[0][0] == votes[1][0] and min(v[1] for v in votes) >= 0.75:
        verdict = votes[0][0]
    return verdict, votes
