"""Rebuild the paired phase 8/9 comparison from offline benchmark responses."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path

from tools.phase8_manifest import adjusted, encode
from tools.phase8_results import validate

ENGINES = ("heuristic", "decider", "kev")


def read_runs(folder):
    reports = {
        prefix: {
            name: json.loads((folder / f"{prefix}-{name}.json").read_text(encoding="utf8"))
            for name in ENGINES
        }
        for prefix in ("phase9", "catalog9", "adj9", "witt9")
    }
    # Optional targeted retest after correcting the slash-as-credit regression.
    retest = folder / "patch9-decider.json"
    if retest.exists():
        reports["patch9"] = {"decider": json.loads(retest.read_text(encoding="utf8"))}
    return reports


def validated(raw, runs):
    cases = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    return {
        name: validate(cases, digest, run, name) for name, run in runs.items() if name in ENGINES
    }


def overlay(base, updates):
    """Only replace measured rows. Each update must include the reversed run too."""
    return {
        name: tuple({**rows, **delta} for rows, delta in zip(pair, updates[name], strict=True))
        if name in updates
        else pair
        for name, pair in base.items()
    }


def metrics(cases, runs):
    summary = {}
    for label in ("catalogue", "capture"):
        group = [c for c in cases if c["label"] == label]
        if not group:
            continue
        ids = [c["number"] for c in group]
        block = {"n": len(group), "candidates": sum(len(c["pool"]) for c in group)}
        if label == "catalogue":
            block["retrieved"] = sum(
                any(t["id"] in c["expected"] for t in c["pool"]) for c in group
            )
        for name in ENGINES:
            fwd, rev = runs[name]
            rows = [fwd[n] for n in ids]
            if any(fwd[n]["top20"] != runs["heuristic"][0][n]["top20"] for n in ids):
                raise ValueError("Different preselection for same input")
            automatic = sum(r["selected"] is not None for r in rows)
            counts = dict(
                selected=automatic,
                review=len(rows) - automatic,
                consulted=sum(bool(r.get("questions")) for r in rows),
                questions=sum(len(q) for r in rows for q in r.get("questions", [])),
                order_changes=sum(fwd[n]["selected"] != rev[n]["selected"] for n in ids),
            )
            if label == "catalogue":
                exact = sum(r["selected"] in r["expected"] for r in rows)
                counts.update(
                    exact=exact,
                    other=automatic - exact,
                    top4=sum(bool(set(r["expected"]) & set(r["top20"][:4])) for r in rows),
                    top20=sum(bool(set(r["expected"]) & set(r["top20"])) for r in rows),
                )
            block[name] = counts
        summary[label] = block
    return summary


def transitions(cases, initial, updated):
    """Paired counts keep a gain on one request from hiding a regression on another."""
    summary = {}
    for name in ENGINES:
        gained, lost, pending_changes = [], [], []
        for c in cases:
            n = c["number"]
            before = initial[name][0][n]["selected"]
            after = updated[name][0][n]["selected"]
            if before == after:
                continue
            if not c["expected"]:
                pending_changes.append(n)
            elif before in c["expected"] and after not in c["expected"]:
                lost.append(n)
            elif before not in c["expected"] and after in c["expected"]:
                gained.append(n)
        summary[name] = dict(gained=gained, lost=lost, pending_changes=pending_changes)
    return summary


def export(path, cases, stages):
    table = []
    for c in cases:
        n = c["number"]
        row = {
            "Nº": n,
            "Artista": c["artist"],
            "Solicitud": c["song"],
            "Referencia": " | ".join(c["expected"] or []),
        }
        for label, runs in stages.items():
            h = runs["heuristic"][0][n]
            row[f"Candidatos {label}"] = h["pool"]
            row[f"Elegibles {label}"] = h["eligible"]
            row[f"Puesto {label}"] = next(
                (p for p, v in enumerate(h["top20"], 1) if v in (c["expected"] or [])), ""
            )
            for name in ENGINES:
                selected = runs[name][0][n]["selected"]
                row[f"{name} {label}"] = (
                    f"https://www.youtube.com/watch?v={selected}" if selected else ""
                )
        table.append(row)
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(table[0]), delimiter=";")
        writer.writeheader()
        writer.writerows(table)


def comparison(folder, reports):
    prev = folder.parent / "fase8"
    raw = gzip.decompress((prev / "candidatos.json.gz").read_bytes())
    cases = json.loads(raw)
    original = json.loads(gzip.decompress((prev / "resultados.json.gz").read_bytes()))
    initial = validated(raw, original["phase8"])
    same = validated(raw, reports["phase9"])
    if "patch9" in reports:
        keys = {(r["artist"], r["song"]) for r in reports["patch9"]["decider"]["results"]}
        patch = encode([c for c in cases if (c["artist"], c["song"]) in keys])
        same = overlay(same, validated(patch, reports["patch9"]))
    extra = gzip.decompress((folder / "ampliacion.json.gz").read_bytes())
    additions = {c["number"]: c for c in json.loads(extra)}
    expanded = [additions.get(c["number"], c) for c in cases]
    for a, b in zip(cases, expanded, strict=True):
        if any(a[k] != b[k] for k in ("number", "artist", "song", "label", "expected")) or not (
            {t["id"] for t in a["pool"]} <= {t["id"] for t in b["pool"]}
        ):
            raise ValueError("Expansion changed the request or lost candidates")
    if set(additions) - {c["number"] for c in cases}:
        raise ValueError("Unknown request")
    enlarged = overlay(same, validated(extra, reports["catalog9"]))
    amendments = json.loads((prev / "ajustes.json").read_text(encoding="utf8"))
    corrected = encode(adjusted(cases, amendments))
    control = (prev / "control.json").read_text(encoding="utf8").encode()
    summary = {
        "sha256": hashlib.sha256(raw).hexdigest(),
        "phase8": metrics(cases, initial),
        "phase9": metrics(cases, same),
        "expanded": metrics(expanded, enlarged),
        "paired": transitions(cases, initial, same),
        "paired_expanded": transitions(cases, initial, enlarged),
        "changed_pools": len(additions),
        "new_queries": sum(bool(c["trace"]["query"]) for c in additions.values()),
    }
    for key, manifest in (("adj9", corrected), ("witt9", control)):
        run = validated(manifest, reports[key])
        summary[key] = metrics(json.loads(manifest), run)
        export(folder / f"{key}.csv", json.loads(manifest), {"F9": run})
    export(
        folder / "comparacion.csv", cases, {"F8": initial, "F9": same, "F9 + catálogo": enlarged}
    )
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--runs", type=Path)
    args = parser.parse_args()
    archive = args.folder / "resultados.json.gz"
    reports = (
        read_runs(args.runs) if args.runs else json.loads(gzip.decompress(archive.read_bytes()))
    )
    summary = comparison(args.folder, reports)
    if args.runs:
        archive.write_bytes(gzip.compress(encode(reports), mtime=0))
    (args.folder / "metricas.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    main()
