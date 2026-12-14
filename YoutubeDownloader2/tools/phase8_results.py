"""Compare frozen local runs and publish a separate review queue for unlabelled songs."""

from __future__ import annotations

import argparse
import csv
import gzip
import hashlib
import json
from pathlib import Path

from tools.phase8_capture import read_audit
from tools.phase8_manifest import adjusted, encode

PROVIDERS = {"before": "heuristic", "heuristic": "heuristic", "decider": "decider", "kev": "kev"}


def validate(cases, digest, run, provider):
    if run["manifest_sha256"] != digest or run["provider"] != provider:
        raise ValueError("Wrong manifest or provider")
    rows = run["results"]
    repeated = [case for case in cases if len(case["pool"]) > 1]
    if len(rows) != len(cases) + len(repeated):
        raise ValueError("Incomplete replay")
    forward = {}
    reverse = {}
    for flipped, items, values in [
        (False, cases, rows[: len(cases)]),
        (True, repeated, rows[len(cases) :]),
    ]:
        for case, row in zip(items, values, strict=True):
            if (
                row["reverse"] != flipped
                or row["pool"] != len(case["pool"])
                or any(case[k] != row[k] for k in ("artist", "song", "expected", "label"))
                or (
                    row["selected"] is not None
                    and row["selected"] not in {r["id"] for r in case["pool"]}
                )
            ):
                raise ValueError(f"Misaligned replay at row {case['number']}")
            if provider != "heuristic" and bool(row.get("questions")) != bool(row["evaluations"]):
                raise ValueError(f"Incomplete inference at row {case['number']}")
            (reverse if flipped else forward)[case["number"]] = row
    if len(forward) != len(cases):
        raise ValueError("Duplicate row number")
    if provider != "heuristic" and not run["transport"]["questions_sent"]:
        raise ValueError("No model calls")
    return forward, reverse


def compare(raw, runs):
    cases = json.loads(raw)
    digest = hashlib.sha256(raw).hexdigest()
    summary = {"sha256": digest, "candidates": sum(len(c["pool"]) for c in cases), "groups": {}}
    groups = summary["groups"]
    selected = {}
    for name, run in runs.items():
        fwd, rev = validate(cases, digest, run, PROVIDERS[name])
        selected[name] = fwd
        for label in ("catalogue", "capture"):
            subset = [c for c in cases if c["label"] == label]
            rows = [fwd[c["number"]] for c in subset]
            block = groups.setdefault(label, {"n": len(rows)})
            count = sum(r["selected"] is not None for r in rows)
            block[name] = dict(
                selected=count,
                review=len(rows) - count,
                consulted=sum(bool(r.get("questions")) for r in rows),
                questions=sum(len(q) for r in rows for q in r.get("questions", [])),
                reversed=sum(c["number"] in rev for c in subset),
                changes=sum(
                    rev[c["number"]]["selected"] != fwd[c["number"]]["selected"]
                    for c in subset
                    if c["number"] in rev
                ),
            )
            if label == "catalogue":
                block["retrieved"] = sum(
                    any(i["id"] in c["expected"] for i in c["pool"]) for c in subset
                )
                good = sum(r["selected"] in r["expected"] for r in rows)
                block[name].update(
                    exact=good,
                    other=count - good,
                    top20=sum(bool(set(r["top20"]) & set(r["expected"])) for r in rows),
                    top4=sum(bool(set(r["top20"][:4]) & set(r["expected"])) for r in rows),
                )
    for label, block in groups.items():
        numbers = [c["number"] for c in cases if c["label"] == label]
        block["both_models"] = sum(
            bool(selected["decider"][n]["selected"])
            and selected["decider"][n]["selected"] == selected["kev"][n]["selected"]
            for n in numbers
        )
        if "before" in selected:
            block["heuristic_changes"] = sum(
                selected["before"][n]["selected"] != selected["heuristic"][n]["selected"]
                for n in numbers
            )
    summary["transport"] = {name: r["transport"] for name, r in runs.items() if "transport" in r}
    return summary, selected


def diagnose(case, ref, heuristic):
    """Separate retrieval, ranking and ID disagreement. Do not relabel alternate uploads."""
    from tools.replay_selection import frozen_pool
    from ytdl_core.config import Config
    from ytdl_core.scorer import rank_results

    target = ref["id"]
    if case["expected"] != [target]:
        raise ValueError("Wrong catalogue ID")
    track = next((i for i in case["pool"] if i["id"] == target), None)
    if not track:
        return {"Etapa": "Ausente", "Diferencia de duración (s)": ""}
    diff = round(abs(track["duration"] - ref["duration"]), 1) if track.get("duration") else ""
    if target in heuristic["top20"]:
        status = "Puesto " + str(heuristic["top20"].index(target) + 1)
    else:
        cfg = Config()
        ranked = rank_results(
            frozen_pool(case, cfg.SEARCH_RRF_K), case["artist"], case["song"], None, cfg
        )
        status = "Fuera de los primeros 20"
        for candidate, score, signals in ranked:
            if candidate["id"] == target and score < cfg.SCORE_THRESHOLD_REJECT:
                status = next((s for s in signals if s.startswith("hard_reject")), "low_score")
                break
    return {"Etapa": status, "Diferencia de duración (s)": diff}


def export(folder, raw, runs, audit, filename):
    summary, selected = compare(raw, runs)
    table = []
    refs = {
        r["number"]: r for r in json.loads((folder / "referencias.json").read_text(encoding="utf8"))
    }
    consistent = []
    for c in json.loads(raw):
        n = c["number"]
        a = audit[n]
        record = {
            "Nº": n,
            "Artista": c["artist"],
            "Solicitud": c["song"],
            "Candidatos": len(c["pool"]),
            "ID de referencia": " | ".join(c["expected"] or []),
        }
        if "before" in runs:
            details = (
                diagnose(c, refs[n], selected["heuristic"][n])
                if c["expected"]
                else {"Etapa": "", "Diferencia de duración (s)": ""}
            )
            record.update(details)
            delta = details["Diferencia de duración (s)"]
            if delta != "" and delta <= 5:
                consistent.append(n)
        for name, fwd in selected.items():
            row = fwd[n]
            record[name] = row["selected"] or ""
            record[f"Título {name}"] = row["title"] or ""
            if name in ("decider", "kev"):
                record[f"Preguntas {name}"] = sum(len(batch) for batch in row["questions"])
        record.update(
            {
                k: a[k]
                for k in (
                    "Acción",
                    "Canción en selección",
                    "Observación",
                    "Enlace",
                    "Otro enlace",
                    "Tercer enlace",
                )
            }
        )
        table.append(record)

    def write_csv(path, entries):
        with path.open("w", encoding="utf-8-sig", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(table[0]), delimiter=";")
            writer.writeheader()
            for item in entries:
                writer.writerow(
                    {
                        key: "'" + v
                        if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r"))
                        else v
                        for key, v in item.items()
                    }
                )

    write_csv(folder / filename, table)
    if "before" in runs:
        write_csv(folder / "revision_230.csv", [r for r in table if not r["ID de referencia"]])
        summary["duration_check"] = {
            "within_5s": len(consistent),
            "exact": {
                name: sum(fwd[n]["selected"] == refs[n]["id"] for n in consistent)
                for name, fwd in selected.items()
            },
        }
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument(
        "--runs", type=Path, help="Import fresh phase8-*.json and adj-*.json benchmarks"
    )
    args = parser.parse_args()
    folder = args.folder
    archive = folder / "resultados.json.gz"
    if args.runs:
        reports = {
            prefix: {
                name: json.loads((args.runs / f"{prefix}-{name}.json").read_text(encoding="utf8"))
                for name in PROVIDERS
                if prefix == "phase8" or name != "before"
            }
            for prefix in ("phase8", "adj", "witt")
        }
    else:
        reports = json.loads(gzip.decompress(archive.read_bytes()))
    raw = gzip.decompress((folder / "candidatos.json.gz").read_bytes())
    amendments = json.loads((folder / "ajustes.json").read_text(encoding="utf8"))
    trial = encode(adjusted(json.loads(raw), amendments))
    control = (folder / "control.json").read_text(encoding="utf8").encode()
    audit = {int(r["Nº"]): r for r in read_audit(folder.parent)}
    summary = {}
    for key, manifest, filename in [
        ("phase8", raw, "comparacion.csv"),
        ("adj", trial, "ajustes.csv"),
        ("witt", control, "control.csv"),
    ]:
        summary[key] = export(folder, manifest, reports[key], audit, filename)
    if args.runs:
        archive.write_bytes(gzip.compress(encode(reports), mtime=0))
    (folder / "metricas.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
    )


if __name__ == "__main__":
    main()
