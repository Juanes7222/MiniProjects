"""Withhold the target ID from keyword search and look it up in a separate local album index."""

import argparse
from collections import Counter
from pathlib import Path

from tools.catalog_experiment import release_cases
from ytdl_core.config import Config
from ytdl_core.discography import load_index
from ytdl_core.json_io import write_json_atomic
from ytdl_core.matching import rule_key, norm
from ytdl_core.scorer import rank_results
from ytdl_core.search import supplement_catalog


def measure(cases, index):
    counts = Counter()
    missed = Counter()
    cfg = Config(ARTIST_INDEX=index)
    for c in cases:
        if c["split"] != "test":
            continue
        counts["requests"] += 1
        artist, song = c["artist"], c["song"]
        album = c["reference_album"]
        cfg.SELECTION_RULES = {rule_key(artist, song): {"album": album}}
        raw = [r for r in c["pool"] if r["id"] not in c["expected"]]
        rows = supplement_catalog(raw, artist, song, cfg, {})
        if not any(r["id"] in c["expected"] for r in rows):
            missed["no_index" if norm(artist) not in index else "not_found"] += 1
            continue
        counts["retrieved"] += 1
        ranked = rank_results(rows, artist, song, c["reference_duration"], cfg)
        valid = [r for r, s, _ in ranked if s >= cfg.SCORE_THRESHOLD_REJECT]
        if any(r["id"] in c["expected"] for r in valid):
            counts["eligible"] += 1
        else:
            reason = next(
                (
                    r.get("_review_reason") or "score"
                    for r, _, _ in ranked
                    if r["id"] in c["expected"]
                ),
                "duration",
            )
            missed[reason] += 1
        if valid:
            counts["first" if valid[0]["id"] in c["expected"] else "other_first"] += 1
    return dict(
        scope="Offline recovery with explicit target album and the label catalogue available. Target removed from initial results.",
        counts=counts,
        missed=missed,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("directory", "index", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    report = measure(release_cases(args.directory), load_index(args.index))
    write_json_atomic(args.output, report)
    print(report)
