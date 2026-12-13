"""Local vocal separation and language votes. Also runnable in an isolated Python env."""

from __future__ import annotations

import json
import subprocess
import sys
from functools import lru_cache
from pathlib import Path
from threading import Lock

_worker_lock = Lock()


def fingerprint_distance(first, second):
    """Minimum bit error over near-aligned Chromaprint frames. Reject short/flat input."""
    if min(len(first), len(second)) < 200 or min(len(set(first)), len(set(second))) < 32:
        return None
    errors = []
    for offset in range(-40, 41):
        a, b = first[max(0, offset) :], second[max(0, -offset) :]
        width = min(len(a), len(b))
        if width >= 200:
            errors.append(sum((x ^ y).bit_count() for x, y in zip(a, b)) / (32 * width))
    return round(min(errors), 5)


def compare_reference(path, reference):
    from .fingerprint import find_fpcalc

    command = find_fpcalc()
    if not command:
        raise ValueError("Missing fpcalc")

    def frames(source):
        source = Path(source).resolve(strict=True)
        if not source.is_file():
            raise ValueError("Expected a local audio file")
        run = subprocess.run(
            [command, "-raw", "-json", "-length", "90", str(source)],
            timeout=30,
            capture_output=True,
            check=True,
        )
        return json.loads(run.stdout)["fingerprint"]

    return fingerprint_distance(frames(path), frames(reference))


def conflict(evidence, song, rule, default_language):
    from .matching import norm

    if rule.get("reference_audio"):
        distance = evidence.get("fingerprint_distance")
        if distance is None or distance > 0.15:
            return "Local reference fingerprint not confirmed"
    requested = norm(song + " " + rule.get("album", "")).split()
    backing = bool(
        {"instrumental", "instrumentales", "karaoke", "pista", "pistas", "playback"}.intersection(
            requested
        )
    )
    if evidence.get("vocals") not in {"present", "likely_instrumental"}:
        return "Insufficient vocal evidence"
    if backing:
        return (
            ""
            if evidence["vocals"] == "likely_instrumental"
            else "Vocals on requested backing track"
        )
    if evidence["vocals"] != "present":
        return "Likely instrumental"
    language = (rule.get("language") or default_language or "").lower().split("-")[0]
    if language and evidence.get("language") != language:
        return "Requested language not confirmed"
    return ""


def summarize(levels, votes):
    # Conservative provisional thresholds. Silence is excluded before this step.
    vocals = "unknown"
    if len(levels) >= 4 and sum(db >= -16 for db in levels) >= 2:
        vocals = "present"
    elif len(levels) >= 6 and max(levels) <= -27:
        vocals = "likely_instrumental"
    language = None
    if len(votes) == 2 and votes[0][0] == votes[1][0] and min(v[1] for v in votes) >= 0.75:
        language = votes[0][0]
    return dict(vocals=vocals, language=language, votes=votes, vocal_db=levels)


@lru_cache(maxsize=1)
def _separator(directory):
    import torch
    from torchaudio.models import hdemucs_high

    model = hdemucs_high(sources=["drums", "bass", "other", "vocals"])
    state = torch.load(directory / "hdemucs_high_trained.pt", map_location="cpu", weights_only=True)
    model.load_state_dict(state)
    device = (
        "cuda"
        if torch.cuda.is_available() and torch.cuda.mem_get_info()[0] > 3 * 1024**3
        else "cpu"
    )
    return model.eval().to(device), device


@lru_cache(maxsize=1)
def _language(directory):
    from faster_whisper import WhisperModel

    return WhisperModel(
        str(directory / "whisper-small"), device="cpu", compute_type="int8", local_files_only=True
    )


def inspect_file(path, directory):
    import numpy as np
    import torch
    from torchaudio.functional import resample

    decoded = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-t",
            "90",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-f",
            "f32le",
            "pipe:1",
        ],
        capture_output=True,
        timeout=45,
        check=True,
    )
    pcm = np.frombuffer(decoded.stdout, dtype="<f4").reshape(-1, 2)
    chunk = 44100 * 6
    levels = []
    halves = [[], []]
    model, device = _separator(directory)
    with torch.inference_mode():
        for start in range(0, len(pcm) - chunk + 1, chunk):
            mix = torch.from_numpy(pcm[start : start + chunk].T.copy()).to(device)
            power = float(mix.square().mean())
            if not np.isfinite(power) or power < 1e-6:
                continue
            mean = mix.mean()
            std = mix.std()
            if std < 1e-5:
                continue
            vocal = model(((mix - mean) / std).unsqueeze(0))[0, 3] * std
            # Ignore boundary artefacts when measuring energy.
            inner = slice(11025, -11025)
            ratio = float(vocal[:, inner].square().mean()) / max(
                float(mix[:, inner].square().mean()), 1e-10
            )
            if not np.isfinite(ratio):
                continue
            db = round(float(10 * np.log10(max(1e-10, ratio))), 2)
            levels.append(db)
            if db >= -16:
                audio = resample(vocal.mean(dim=0).cpu(), 44100, 16000).numpy()
                halves[int(2 * start >= len(pcm))].append(audio)
    votes = []
    for clips in halves:
        if len(clips) < 2:
            continue
        clip = np.concatenate(clips[:5])
        code, confidence, _ = _language(directory).detect_language(audio=clip)
        votes.append([code, round(float(confidence), 4)])
    return summarize(levels, votes)


def inspect_local(path, directory, python=""):
    with _worker_lock:
        if not python:
            return inspect_file(path, Path(directory))
        result = subprocess.run(
            [python, "-I", str(Path(__file__).resolve()), str(directory), str(path)],
            timeout=300,
            check=True,
            capture_output=True,
        )
        return json.loads(result.stdout)


if __name__ == "__main__":
    print(json.dumps(inspect_file(Path(sys.argv[2]), Path(sys.argv[1])), allow_nan=False))
