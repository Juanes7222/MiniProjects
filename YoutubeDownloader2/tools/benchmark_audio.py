"""Exercise local Chromaprint alignment on two distinct recordings of at least 120 seconds."""

from __future__ import annotations

import argparse
import subprocess
import tempfile
from pathlib import Path
from time import perf_counter

from ytdl_core.audio_match import compare_files
from ytdl_core.json_io import write_json_atomic


def evaluate(first, other):
    with tempfile.TemporaryDirectory(prefix="audio-test-") as tmp:

        def render(name, inputs, graph):
            path = Path(tmp) / (name + ".mp3")
            cmd = ["ffmpeg", "-nostdin", "-v", "error"]
            for source in inputs:
                cmd += ["-i", str(source.resolve(strict=True))]
            subprocess.run(
                [
                    *cmd,
                    "-filter_complex",
                    graph,
                    "-map",
                    "[out]",
                    "-t",
                    "90",
                    "-b:a",
                    "96k",
                    str(path),
                ],
                check=True,
                timeout=60,
            )
            return path

        cases = [
            ("reencoded", render("gain", [first], "[0:a]volume=0.35[out]"), "match"),
            (
                "cut_19s",
                render("cut", [first], "[0:a]atrim=start=19,asetpts=PTS-STARTPTS[out]"),
                "match",
            ),
            ("intro_12s", render("intro", [first], "[0:a]adelay=12000:all=1[out]"), "match"),
            ("different", other, "different"),
            (
                "same_intro_only",
                render(
                    "join",
                    [first, other],
                    "[0:a]atrim=end=30,asetpts=PTS-STARTPTS[a];[1:a]asetpts=PTS-STARTPTS[b];[a][b]concat=n=2:v=0:a=1[out]",
                ),
                "different",
            ),
            ("short", render("short", [first], "[0:a]atrim=end=12[out]"), "insufficient"),
            ("silence", render("silent", [first], "[0:a]volume=0[out]"), "insufficient"),
        ]
        results = []
        for name, path, target in cases:
            started = perf_counter()
            row = compare_files(path, first)
            results.append(
                dict(
                    case=name,
                    expected=target,
                    ms=round((perf_counter() - started) * 1000, 1),
                    **row,
                )
            )
        return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("first", "other", "report"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    if args.report.resolve() in {args.first.resolve(), args.other.resolve()}:
        parser.error("El informe debe quedar separado del audio")
    rows = evaluate(args.first, args.other)
    write_json_atomic(args.report, rows)
    for row in rows:
        print(row["case"], row["verdict"], row["fingerprint_distance"], row.get("offset_seconds"))
