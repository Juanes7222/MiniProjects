"""Replay captured pools or retrieve live metadata for the eleven reviewed songs."""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path

from ytdl_core.config import Config
from ytdl_core.editions import unresolved
from ytdl_core.kev import KevClassifier
from ytdl_core.decider import DeciderClassifier
from ytdl_core.matching import load_rules, media_id, rule_key
from ytdl_core.scorer import rank_results
from ytdl_core.search import global_fusion, fuse_queries, reciprocal_rank, search_all_sources

CASES = Path(__file__).resolve().parents[1] / "tests" / "selection_cases.json"
FIELDS = "id title channel channel_id channel_url artists artist_ids artist_roles recording_id album album_id year duration language description view_count _source _source_count _hits _rrf".split()


def frozen_pool(case, k):
    if case.get("rounds"):
        rows = []
        caps = {}
        for group in case["rounds"]:
            caps[group["source"]] = group["cap"]
            rows.extend(fuse_queries(**{**group, "cap": None}, k=k))
        return global_fusion(rows + case.get("catalog", []), k, caps)
    return [
        dict(row, _rrf=reciprocal_rank(row["_hits"], k)) if row.get("_hits") else row
        for row in case["pool"]
    ]


def evaluate(case, client, cfg, reverse=False):
    artist, song = case["artist"], case["song"]
    rule = cfg.SELECTION_RULES.get(rule_key(artist, song), {})
    raw = frozen_pool(case, cfg.SEARCH_RRF_K)
    reference = {**case.get("reference", {}), **rule}
    if reference.get("album"):
        raw = [dict(row, _reference_album=reference["album"]) for row in raw]
    if reverse:
        raw = raw[::-1]
    previous = rank_results([case["previous"]], artist, song, None, cfg)
    previous_reason = None
    if not previous:
        previous_reason = "duration"
    else:
        old, points, signals = previous[0]
        previous_reason = old.get("_review_reason")
        if not previous_reason and points < cfg.SCORE_THRESHOLD_REJECT:
            previous_reason = next(
                (name for name in signals if name.startswith("hard_reject")), "low_score"
            )
    start = time.monotonic()
    ranked = rank_results(raw, artist, song, case.get("reference_duration"), cfg)
    valid = [row for row, score, _ in ranked if score >= cfg.SCORE_THRESHOLD_REJECT]
    ids = [media_id(row) for row in valid]
    best = valid[0] if valid else None
    if client and best and not best.get("_confirmed"):
        best, ranked = client.select(artist, song, [r for r, _, _ in ranked], reference)
    if best and unresolved(best):
        best = None
    elapsed = time.monotonic() - start
    return {
        "artist": artist,
        "song": song,
        "pool": len(raw),
        "eligible": len(valid),
        "previous": case["previous"]["id"],
        "previous_filter_reason": previous_reason,
        "heuristic": ids[0] if ids else None,
        "selected": media_id(best or {}) or None,
        "title": best and best["title"],
        "expected": case.get("expected"),
        "top20": ids[:20],
        "elapsed_ms": round(elapsed * 1000, 1),
        "evaluations": [
            {
                "id": media_id(row),
                "gates": row.get("_decision_failed_gates"),
                "dimensions": row.get("_decision_dimensions"),
                "score": row.get("_decision_score"),
                "choice": row.get("_decision_choice_probability"),
                "comparison": row.get("_decision_comparison"),
            }
            for row, _, _ in ranked
            if row.get("_decision_evaluated")
        ],
    }


def metrics(rows):
    labelled = [r for r in rows if r["expected"] is not None]
    positive = [r for r in labelled if r["expected"]]
    auto = [r for r in labelled if r["selected"]]

    def rate(data, fn):
        return sum(fn(r) for r in data) / len(data) if data else None

    times = [r["elapsed_ms"] for r in rows]
    return {
        "n": len(rows),
        "labelled": len(labelled),
        "review": rate(rows, lambda r: not r["selected"]),
        "recall@4": rate(positive, lambda r: bool(set(r["top20"][:4]) & set(r["expected"]))),
        "recall@20": rate(positive, lambda r: bool(set(r["top20"]) & set(r["expected"]))),
        "top1": rate(positive, lambda r: r["selected"] in r["expected"]),
        "false_accept_rate": rate(auto, lambda r: r["selected"] not in r["expected"]),
        "median_ms": statistics.median(times) if times else None,
        "p95_ms": sorted(times)[max(0, (len(times) * 95 + 99) // 100 - 1)] if times else None,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=CASES)
    parser.add_argument("--capture", type=Path)
    provider = parser.add_mutually_exclusive_group()
    provider.add_argument("--decider-url")
    provider.add_argument("--kev-url")
    parser.add_argument("--selection-rules", type=Path)
    parser.add_argument("--reverse", action="store_true")
    parser.add_argument("--rrf-k", type=int, default=30)
    parser.add_argument(
        "--sweep", action="store_true", help="Rescore a frozen pool with k=10,30,60 offline"
    )
    args = parser.parse_args()
    cfg = Config(SEARCH_RRF_K=args.rrf_k)
    if args.selection_rules:
        cfg.SELECTION_RULES = load_rules(args.selection_rules)
    cases = json.loads(args.input.read_text(encoding="utf8"))
    if args.sweep:
        if any("pool" not in c for c in cases):
            parser.error("--sweep needs a frozen capture")
        results = {}
        for k in (10, 30, 60):
            cfg.SEARCH_RRF_K = k
            run = [evaluate(case, None, cfg) for case in cases]
            results[k] = dict(metrics(run), selected=[r["selected"] for r in run])
        print(json.dumps(results, indent=2))
        return
    client = (
        (KevClassifier if args.kev_url else DeciderClassifier)(
            url=args.kev_url or args.decider_url,
            threshold=cfg.DECISION_DEFAULT_THRESHOLD,
            max_candidates=cfg.DECISION_MAX_CANDIDATES,
        )
        if args.decider_url or args.kev_url
        else None
    )
    rows = []
    try:
        for c in cases:
            if "pool" not in c:
                start = time.monotonic()
                rounds, catalog = [], []
                raw = search_all_sources(
                    c["artist"],
                    c["song"],
                    ["youtube"],
                    {
                        "config": cfg,
                        "max_results": cfg.DEFAULT_MAX_RESULTS,
                        "capture_rounds": rounds,
                        "capture_catalog": catalog,
                    },
                    config=cfg,
                    cache=False,
                )
                c["search_ms"] = round((time.monotonic() - start) * 1000, 1)

                def compact(row):
                    return {k: row[k] for k in FIELDS if k in row}

                c["pool"] = [compact(r) for r in raw]
                c["catalog"] = [compact(r) for r in catalog]
                c["rounds"] = [
                    dict(g, batches=[[compact(r) for r in batch] for batch in g["batches"]])
                    for g in rounds
                ]
            row = evaluate(c, client, cfg, args.reverse)
            row["search_ms"] = c.get("search_ms")
            rows.append(row)
        if args.capture:
            args.capture.write_text(
                json.dumps(cases, ensure_ascii=False, indent=2), encoding="utf8"
            )
        print(json.dumps({"summary": metrics(rows), "results": rows}, ensure_ascii=False, indent=2))
    finally:
        if client and hasattr(client, "close"):
            client.close()


if __name__ == "__main__":
    main()
