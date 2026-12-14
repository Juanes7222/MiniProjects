"""Summarize local frozen benchmarks without mixing pools or treating captures as labels."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ytdl_core.json_io import write_json_atomic


def summarize(report):
    forward = [row for row in report["results"] if not row["reverse"]]
    controls = [r for r in forward if r["label"] != "capture"]
    captures = [r for r in forward if r["label"] == "capture"]
    if any(r["expected"] is None for r in controls):
        raise ValueError("Missing expected selection for a control")
    negative = [r for r in controls if r["label"] == "album_score" and not r["expected"]]
    positive = [r for r in controls if r["label"] == "album_score" and r["expected"]]
    # Early frozen reports only repeated requests with multiple candidates.
    repeats = [r for r in forward if r.get("repeat", r["pool"] >= 2)]
    inverted = [r for r in report["results"] if r["reverse"]]
    if keys(repeats) != keys(inverted):
        raise ValueError("Reverse runs do not match forward inputs")
    return {
        "provider": report["provider"],
        "controls": len(controls),
        "correct": sum(r["selected"] in (r["expected"] or [None]) for r in controls),
        "album_positive": len(positive),
        "album_correct": sum(r["selected"] in r["expected"] for r in positive),
        "album_negative": len(negative),
        "album_false_accepts": sum(r["selected"] is not None for r in negative),
        "questions_controls": sum(len(batch) for r in controls for batch in r.get("questions", [])),
        "reversed": len(repeats),
        "order_changes": sum(
            x["selected"] != y["selected"] for x, y in zip(repeats, inverted, strict=True)
        ),
        "captures": len(captures),
        "captures_labelled": sum(r["expected"] is not None for r in captures),
        "captures_for_review": sum(r["selected"] is None for r in captures),
        "questions_captures": sum(len(batch) for r in captures for batch in r.get("questions", [])),
        "capture_choices": [
            {
                "artist": r["artist"],
                "song": r["song"],
                "selected": r["selected"],
                "expected": r["expected"],
                "candidates": r["pool"],
                "eligible": r["eligible"],
                "previous_filter": r.get("previous_filter_reason"),
            }
            for r in captures
        ],
    }


def keys(rows):
    return [(r["artist"], r["song"], r["label"], r["expected"], r["pool"]) for r in rows]


def compare(reports):
    digest = reports[0].get("manifest_sha256")
    if not digest or any(r.get("manifest_sha256") != digest for r in reports):
        raise ValueError("All benchmarks must use the same frozen manifest")
    requests = keys([r for r in reports[0]["results"] if not r["reverse"]])
    if any(
        keys([r for r in report["results"] if not r["reverse"]]) != requests for report in reports
    ):
        raise ValueError("Different requests, labels or candidate counts")
    return {
        "manifest_sha256": digest,
        "requests": len(requests),
        "runs": [summarize(r) for r in reports],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument(
        "reports", type=Path, nargs="+", help="In comparison order, e.g. baseline then current"
    )
    args = parser.parse_args()
    result = compare([json.loads(path.read_text(encoding="utf8")) for path in args.reports])
    for run, path in zip(result["runs"], args.reports, strict=True):
        run["report"] = path.name
    write_json_atomic(args.output, result)


if __name__ == "__main__":
    main()
