"""Offline review ordering on known release IDs. No manual feedback is synthesized."""

from __future__ import annotations

import argparse
from pathlib import Path

from tools.catalog_experiment import release_cases, perturbed_duration
from ytdl_core.active_review import capture_competition, prioritize
from ytdl_core.config import Config
from ytdl_core.json_io import write_json_atomic
from ytdl_core.learned import load_ranker
from ytdl_core.matching import norm
from ytdl_core.scorer import rank_results


def run(cases, model):
    cfg = Config(SELECTION_RANKER=model)
    queue = []
    wrong = set()
    for c in cases:
        if c["split"] != "test":
            continue
        ranked = rank_results(
            c["pool"], c["artist"], c["song"], perturbed_duration(c, "jitter_3"), cfg
        )
        eligible = [r for r, s, _ in ranked if s >= cfg.SCORE_THRESHOLD_REJECT]
        if not any(r["id"] in c["expected"] for r in eligible):
            continue
        capture_competition(ranked)
        row = eligible[0]
        key = f"{c['artist']}::{c['song']}::{c['reference_album']}"
        if row["id"] not in c["expected"]:
            wrong.add(key)
        suspect = bool(row.get("_fp_risk"))
        queue.append(
            dict(
                key=key,
                artist=c["artist"],
                song=c["song"],
                path=True,
                suspect=suspect,
                entry=dict(
                    id=row["id"],
                    decision_needs_review=suspect,
                    selection_snapshot={"competition": row.get("_competition")},
                ),
            )
        )
    queue.sort(key=lambda c: (not c["suspect"], c["key"]))

    def counts(ordered):
        return {
            str(n): dict(
                wrong=sum(c["key"] in wrong for c in ordered[:n]),
                artists=len({norm(c["artist"]) for c in ordered[:n]}),
            )
            for n in (25, 50, 100, 200)
        }

    return dict(
        n=len(queue),
        errors=len(wrong),
        previous=counts(queue),
        active=counts(prioritize(queue, {})),
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("ranker", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cases = list(release_cases(args.directory))
    report = dict(heuristic=run(cases, {}), lambdamart=run(cases, load_ranker(args.ranker)))
    write_json_atomic(args.output, report)
    print(report)
