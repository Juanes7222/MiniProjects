"""Run local audio controls created with audio_controls.ps1. No network calls."""

import argparse
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from ytdl_core.acoustic import compare_reference, conflict, inspect_local
from ytdl_core.json_io import write_json_atomic


def evaluate(directory, models, python):
    evidence = {}
    for name in ("instrumental", "es", "en", "mixed"):
        evidence[name] = inspect_local(directory / f"{name}.wav", models, python)
    with TemporaryDirectory() as folder:
        sample = Path(folder) / "sample.mp3"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-i",
                str(directory / "es.wav"),
                "-b:a",
                "128k",
                str(sample),
            ],
            timeout=45,
            check=True,
        )
        distances = {
            name: compare_reference(sample, directory / f"{name}.wav") for name in evidence
        }
        evidence["mp3"] = inspect_local(sample, models, python)
        evidence["mp3"]["fingerprint_distance"] = distances["es"]
    checks = {
        "spanish": not conflict(evidence["es"], "Song", {}, "es"),
        "english": not conflict(evidence["en"], "Song", {}, "en"),
        "wrong_language": bool(conflict(evidence["en"], "Song", {}, "es")),
        "instrumental": not conflict(evidence["instrumental"], "Song (Instrumental)", {}, ""),
        "missing_vocals": bool(conflict(evidence["instrumental"], "Song", {}, "")),
        "mixed_review": bool(conflict(evidence["mixed"], "Song", {}, "es")),
        "mp3": not conflict(evidence["mp3"], "Song", dict(reference_audio="es.wav"), "es"),
        "other_reference": bool(
            conflict(
                dict(evidence["mp3"], fingerprint_distance=distances["en"]),
                "Song",
                dict(reference_audio="en.wav"),
                "es",
            )
        ),
    }
    return dict(
        scope="Synthetic spoken voice over generated tones. No singing or artist labels.",
        checks=checks,
        distances=distances,
        evidence=evidence,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("models", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--audio-python", type=Path)
    args = parser.parse_args()
    report = evaluate(args.directory, args.models, args.audio_python)
    write_json_atomic(args.output, report)
    print(report["checks"])
    if not all(report["checks"].values()):
        raise SystemExit(1)
