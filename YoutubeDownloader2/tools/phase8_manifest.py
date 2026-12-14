"""Prepare a deterministic, ID-based catalogue benchmark without injecting expected answers."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

from tools.phase8_capture import read_audit
from ytdl_core.discography import load_index
from ytdl_core.json_io import write_json_atomic
from ytdl_core.matching import norm


def catalogue(rows, index):
    by_id = {a: {track["id"]: track for track in data["tracks"]} for a, data in index.items()}
    candidates = []
    for row in rows:
        who = row["Artista solicitado"]
        song = row["Canción solicitada"]
        if (
            row["Acción"] != "Conservar"
            or row["Resultado"] != "Confirmada"
            or row["Fuente"] != "YT"
            or row["Otra fuente"] != "Apple"
            or norm(who) != norm(row["Crédito encontrado"])
            or norm(song) != norm(row["Título encontrado"])
        ):
            continue
        video = re.fullmatch(
            r"https://www\.youtube\.com/watch\?v=([a-zA-Z0-9_-]{11})", row["Enlace"]
        )
        track = by_id.get(norm(who), {}).get(video[1]) if video else None
        apple = re.search(r"(?:[?&]i=|/song/(?:[^/]+/)?)(\d+)(?:&|$)", row["Otro enlace"])
        if (
            not track
            or not apple
            or not row["Álbum"]
            or norm(track["title"]) != norm(song)
            or norm(track.get("album") or "") != norm(row["Álbum"])
            or not 60 <= track["duration"] <= 1080
        ):
            continue
        candidates.append(
            dict(
                number=int(row["Nº"]),
                artist=who,
                song=song,
                album=row["Álbum"],
                id=track["id"],
                apple_id=apple[1],
                channel=index[norm(who)]["channel"],
                youtube=row["Enlace"],
                apple=row["Otro enlace"],
                duration=track["duration"],
            )
        )
    counts = {field: Counter(r[field] for r in candidates) for field in ("id", "apple_id")}
    return [r for r in candidates if all(counts[key][r[key]] == 1 for key in counts)]


def sample(references, cap=3):
    groups = defaultdict(list)
    for entry in references:
        groups[entry["artist"]].append(entry)

    def order(row):
        return (row["id"] != "E_ryat31qT8", hashlib.sha256(row["id"].encode()).hexdigest())

    return sorted(
        row["number"] for group in groups.values() for row in sorted(group, key=order)[:cap]
    )


def build(rows, refs, selected, folder, pending_ids):
    if set(selected) & set(pending_ids):
        raise ValueError("Unresolved rows cannot be controls")
    by_number = {e["number"]: e for e in refs}
    cases = []
    for r in rows:
        number = int(r["Nº"])
        pending = number in pending_ids
        if not pending and number not in selected:
            continue
        entry = json.loads((folder / f"{number}.json").read_text(encoding="utf8"))
        if (entry["number"], entry["artist"], entry["song"]) != (
            number,
            r["Artista solicitado"],
            r["Canción solicitada"],
        ):
            raise ValueError(f"Wrong capture at {number}")
        if not entry["pool"]:
            raise ValueError(f"Missing candidates at {number}")
        ref = None if pending else by_number[number]
        # A reference is an evaluation target only. Never add it to the pool.
        cases.append(
            dict(
                number=number,
                artist=entry["artist"],
                song=entry["song"],
                pool=entry["pool"],
                label="capture" if pending else "catalogue",
                expected=[ref["id"]] if ref else None,
                previous=entry["pool"][0],
                trace=entry["trace"],
                notes=entry["notes"],
            )
        )
    if {r["number"] for r in cases if r["label"] == "catalogue"} != set(selected):
        raise ValueError("Incomplete reference set")
    if len(cases) != len(selected) + len(pending_ids):
        raise ValueError("Incomplete capture set")
    return cases


def adjusted(cases, amendments):
    """Re-test reviewed titles against their original pools, without repeating searches."""
    by_number = {r["number"]: r for r in cases if r["label"] == "capture"}
    if len({r["number"] for r in amendments}) != len(amendments):
        raise ValueError("Duplicate amendment")
    return [
        dict(
            by_number[r["number"]],
            artist=r["artist"],
            song=r["song"],
            expected=r["expected"],
            label="catalogue" if r["expected"] else "capture",
        )
        for r in amendments
    ]


def encode(cases):
    return json.dumps(cases, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("folder", type=Path)
    p.add_argument("--audit", type=Path, default=Path("auditoria_song"))
    p.add_argument("--index", type=Path, default=Path("artist-index.local.json"))
    p.add_argument("--captures", type=Path)
    p.add_argument(
        "--adjusted", type=Path, help="Export the twelve reviewed cases to this JSON file"
    )
    args = p.parse_args()
    args.folder.mkdir(parents=True, exist_ok=True)
    if args.adjusted:
        cases = json.loads(gzip.decompress((args.folder / "candidatos.json.gz").read_bytes()))
        amendments = json.loads((args.folder / "ajustes.json").read_text(encoding="utf8"))
        args.adjusted.write_bytes(encode(adjusted(cases, amendments)))
        return
    rows = read_audit(args.audit)
    cohort = args.folder / "entrada.json"
    if not args.captures:
        if not cohort.exists():
            write_json_atomic(cohort, [int(r["Nº"]) for r in rows if r["Acción"] == "Revisar"])
        refs = catalogue(rows, load_index(args.index))
        ids = sample(refs)
        write_json_atomic(args.folder / "referencias.json", refs)
        write_json_atomic(args.folder / "muestra.json", ids)
        print(len(refs), len(ids), len({r["artist"] for r in refs}), 386 in ids)
        return
    refs = json.loads((args.folder / "referencias.json").read_text(encoding="utf8"))
    ids = json.loads((args.folder / "muestra.json").read_text(encoding="utf8"))
    cases = build(
        rows, refs, ids, args.captures, set(json.loads(cohort.read_text(encoding="utf8")))
    )
    raw = encode(cases)
    (args.folder / "candidatos.json.gz").write_bytes(gzip.compress(raw, mtime=0))
    print(len(cases), sum(len(row["pool"]) for row in cases), hashlib.sha256(raw).hexdigest())


if __name__ == "__main__":
    main()
