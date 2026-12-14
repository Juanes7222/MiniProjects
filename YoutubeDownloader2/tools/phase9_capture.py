"""Measure the incremental catalogue search on the frozen phase 8 pools."""

from __future__ import annotations

import argparse
import gzip
import json
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tools.phase8_capture import FIELDS
from tools.phase8_manifest import encode
from tools.replay_selection import frozen_pool
from ytdl_core.adaptive import plan_queries
from ytdl_core.config import Config
from ytdl_core.discography import catalog_hint, load_index
from ytdl_core.matching import norm
from ytdl_core.scorer import rank_results
from ytdl_core.search import _dedup_results, search_with_variants, supplement_catalog


def expand(case, cfg):
    artist, song = case["artist"], case["song"]
    clue = catalog_hint(cfg.ARTIST_INDEX.get(norm(artist)), song)
    rows = frozen_pool(case, cfg.SEARCH_RRF_K)
    notes = []
    opts = dict(
        config=cfg,
        max_results=6,
        global_fusion=True,
        catalog_notes=notes,
        _search_error=threading.Event(),
    )
    query = None
    if clue:
        previous = [h["query"] for r in rows for h in r.get("_hits", []) if h.get("query")]
        plan = plan_queries(
            artist,
            song,
            rank_results(rows, artist, song, None, cfg),
            cfg.SCORE_THRESHOLD_REJECT,
            None,
            {},
            previous,
            clue,
        )
        if plan and "catálogo" in plan["trigger"]:
            query = plan["queries"][0]
            more = search_with_variants(artist, song, "youtube", opts, queries=[query])
            if opts["_search_error"].is_set():
                raise RuntimeError(f"Failed search at row {case['number']}")
            rows = _dedup_results(rows + [r for r in more if r.get("id")], cfg.SEARCH_RRF_K)
    rows = supplement_catalog(rows, artist, song, cfg, opts, cache=False)
    pool = [{k: r[k] for k in [*FIELDS, "_display_title"] if r.get(k) is not None} for r in rows]
    if not query and pool == case["pool"]:
        return None
    return dict(
        case, pool=pool, notes=notes, trace=dict(query=query, added=len(pool) - len(case["pool"]))
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--index", type=Path, default=Path("artist-index.local.json"))
    parser.add_argument(
        "--base", type=Path, default=Path("auditoria_song/fase8/candidatos.json.gz")
    )
    args = parser.parse_args()
    cases = json.loads(gzip.decompress(args.base.read_bytes()))
    cfg = Config(ARTIST_INDEX=load_index(args.index))
    with ThreadPoolExecutor(max_workers=3) as pool:
        changes = [c for c in pool.map(lambda c: expand(c, cfg), cases) if c]
    print(
        len(changes),
        sum(bool(c["trace"]["query"]) for c in changes),
        sum(c["trace"]["added"] for c in changes),
    )
    args.destination.write_bytes(gzip.compress(encode(changes), mtime=0))


if __name__ == "__main__":
    main()
