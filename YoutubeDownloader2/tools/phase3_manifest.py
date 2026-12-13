"""Freeze the same retrieval, control and release comparisons for both local providers."""

import argparse
import json
from collections import Counter
from pathlib import Path

from tools.benchmark_recordings import controls, question_controls, tie_control
from tools.catalog_experiment import release_cases
from tools.replay_selection import frozen_pool
from ytdl_core.config import Config
from ytdl_core.discography import load_index
from ytdl_core.json_io import write_json_atomic
from ytdl_core.matching import norm, rule_key
from ytdl_core.scorer import rank_results
from ytdl_core.search import supplement_catalog


def augment(case, cfg):
    raw = frozen_pool(case, cfg.SEARCH_RRF_K)
    artist, song = case["artist"], case["song"]
    cfg.SELECTION_RULES = {rule_key(artist, song): case.get("rule", {})}
    rows = supplement_catalog(raw, artist, song, cfg, {})
    key = norm(artist)
    clean = {k: v for k, v in case.items() if k not in ("rounds", "catalog")}
    return dict(clean, pool=rows, repertoire={key: cfg.ARTIST_INDEX.get(key, {}).get("titles", [])})


def paired(cases):
    # Present the same performance title on two releases, one candidate at a time.
    counts = Counter()
    for case in cases:
        artist = norm(case["artist"])
        if case["split"] == "train" or counts[artist] >= 5:
            continue
        ranked = rank_results(case["pool"], case["artist"], case["song"], None, Config())
        valid = [r["id"] for r, score, _ in ranked if score >= Config.SCORE_THRESHOLD_REJECT]
        positive = case["expected"][0]
        if positive not in valid or len(valid) < 2:
            continue
        other = next(v for v in valid if v != positive)
        counts[artist] += 1
        for vid in (positive, other):
            row = next(r for r in case["pool"] if r["id"] == vid)
            yield dict(
                artist=case["artist"],
                song=case["song"],
                pool=[row],
                previous=row,
                reference={"album": case["reference_album"]},
                split=case["split"],
                label="album_score",
                expected=[vid] if vid == positive else [],
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("capture", "directory", "index", "output"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    cfg = Config(ARTIST_INDEX=load_index(args.index))
    cases = list(release_cases(args.directory))
    inputs = json.loads(args.capture.read_text(encoding="utf8"))
    rows = [augment(c, cfg) for c in inputs]
    rows.extend(controls() + question_controls() + [dict(tie_control(), label="tie", expected=[])])
    rows.extend(paired(cases))
    write_json_atomic(args.output, rows)
    print(Counter((c.get("label", "capture"), c.get("split")) for c in rows))


if __name__ == "__main__":
    main()
