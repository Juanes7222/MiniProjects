"""Capture public song search results without audio, rules or model calls."""

from __future__ import annotations

import argparse
import csv
import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from ytdl_core.config import Config
from ytdl_core.discography import load_index
from ytdl_core.json_io import write_json_atomic
from ytdl_core.search import search_all_sources

FIELDS = "id title channel channel_id artists artist_ids artist_roles recording_id album album_id year duration language view_count _source _sources _source_count _hits _credit_conflict".split()


def read_audit(folder):
    with (folder / "auditoria.csv").open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def collect(rows, dest, index, workers=4):
    dest.mkdir(exist_ok=True, parents=True)
    cfg = Config(ARTIST_INDEX=load_index(index) if index else {})

    def fetch(row):
        number = int(row["Nº"])
        artist, song = row["Artista solicitado"], row["Canción solicitada"]
        path = dest / f"{number}.json"
        if path.exists():
            data = json.loads(path.read_text(encoding="utf8"))
            if (data["artist"], data["song"]) == (artist, song) and data["pool"]:
                return "cached"
        trace = {}
        notes = []
        opts = dict(
            max_results=6,
            min_duration=60,
            max_duration=1080,
            config=cfg,
            search_trace=trace,
            catalog_notes=notes,
        )
        try:
            hits = search_all_sources(artist, song, ["youtube"], opts, config=cfg, cache=False)
            pool = [
                {key: item[key] for key in FIELDS if item.get(key) is not None}
                for item in hits
                if item.get("id")
            ]
            write_json_atomic(
                path,
                dict(number=number, artist=artist, song=song, pool=pool, trace=trace, notes=notes),
            )
            return f"{number} {len(pool)}"
        except Exception as exc:
            return f"{number} error {type(exc).__name__}: {str(exc)[:120]}"

    with ThreadPoolExecutor(max_workers=workers) as executor:
        for i, line in enumerate(executor.map(fetch, rows), 1):
            print(i, line, flush=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("audit", type=Path)
    p.add_argument("output", type=Path)
    p.add_argument("--index", type=Path)
    p.add_argument("--ids", type=Path, help="JSON array of original row numbers")
    p.add_argument("--workers", type=int, default=4)
    args = p.parse_args()
    rows = read_audit(args.audit)
    ids = (
        set(json.loads(args.ids.read_text(encoding="utf8")))
        if args.ids
        else {int(r["Nº"]) for r in rows if r["Acción"] == "Revisar"}
    )
    collect(
        [r for r in rows if int(r["Nº"]) in ids],
        args.output,
        args.index,
        max(1, min(args.workers, 6)),
    )


if __name__ == "__main__":
    main()
