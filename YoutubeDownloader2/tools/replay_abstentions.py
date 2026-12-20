"""Replay recorded votes against local catalogue metadata without network or writes."""

from __future__ import annotations

import argparse
from collections import Counter
from contextlib import closing
import gzip
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch

from ytdl_core.cache import cache_root
from ytdl_core.catalogue_choice import load_references, resolve_catalogue
from ytdl_core.config import Config
from ytdl_core.matching import load_rules, norm
from ytdl_core.scorer import rank_results

TIES = {"finalists_unknown", "finalists_inconsistent", "conflicting_releases"}


def latest(folder):
    uri = (folder / ".ytdl-history.sqlite3").resolve().as_uri() + "?mode=ro"
    with closing(sqlite3.connect(uri, uri=True)) as db:
        return {
            (a, s): json.loads(data)
            for a, s, data in db.execute(
                "SELECT artist,song,detail FROM attempts WHERE mode IN ('Descarga','Selección') ORDER BY id"
            )
        }


def evidence(needed, index, search):
    # Older snapshots saved performer names but omitted catalogue IDs.
    # Only fill in missing fields from the very same video.
    found = {}
    if index.exists():
        for artist in json.loads(index.read_bytes())["artists"].values():
            for row in artist.get("tracks", []):
                if row.get("id") in needed:
                    found[row["id"]] = row
    for file in search.rglob("*.json"):
        try:
            rows = json.loads(file.read_bytes())["v"]
        except (OSError, ValueError, KeyError):
            continue
        for row in rows or []:
            if row.get("id") in needed and row.get("artist_ids"):
                found.setdefault(row["id"], row)
    return found


def replay(artist, song, candidates, catalogue, config):
    reason = candidates[0]["review"]
    entries = []
    for c in candidates:
        if reason.startswith("finalists_") and c.get("finalist") not in ("A", "B"):
            continue
        if reason == "conflicting_releases" and "conflicting_releases" not in (
            c.get("gates") or []
        ):
            if c.get("review") == "question_budget":
                return None
            continue
        if not c.get("dimensions"):
            if c.get("review") == "question_budget":
                return None
            continue
        data = catalogue.get(c["id"], {})
        names = c.get("artists") or data.get("artists") or []
        if names and norm(", ".join(names)) != norm(c.get("artist") or ""):
            return None
        entries.append(
            dict(
                c,
                _source=c["source"],
                artists=names,
                artist_ids=c.get("artist_ids") or data.get("artist_ids"),
                recording_id=c.get("recording_id") or data.get("recording_id"),
                album_id=c.get("album_id") or data.get("album_id"),
            )
        )
    ranked = rank_results(entries, artist, song, None, config)
    by_id = {row["id"]: row for row, _, _ in ranked}
    judged = []
    for c in entries:
        row = by_id.get(c["id"])
        if not row or row.get("_review_reason") or row["_composite_score"] < 0:
            return None
        conflict = "conflicting_releases" in (c.get("gates") or [])
        if conflict and not (c.get("conflict_with") or row.get("_conflict_with")):
            return None
        row.update(
            _decision_dimensions=c["dimensions"],
            _decision_score=c["verdict"],
            _decision_evaluated=True,
            _decision_stable="unstable_answers" not in (c.get("gates") or []),
            _decision_approved=c.get("gates") == [reason] and not conflict,
            _decision_failed_gates=[]
            if not conflict and c.get("gates") == [reason]
            else c.get("gates"),
            _decision_comparison=dict(c.get("comparison") or {"votes": []}),
            _decision_finalist=c.get("finalist"),
            _heuristic_score=c["score"],
            _release_conflict=conflict,
            _conflict_with=c.get("conflict_with") or row.get("_conflict_with"),
            _language_hint=c.get("language_hint"),
            _language_required=c.get("language_required"),
            _required_recording=c.get("required_recording"),
            _edition_tags=c.get("editions") or [],
            _edition_risk=c.get("edition_risk"),
            _risk_before_release=c.get("risk_before_release")
            if c.get("risk_before_release") is not None
            else row.get("_candidate_edition_risk", True),
        )
        judged.append(row)
    return resolve_catalogue(judged, {}, song, config.DECISION_DEFAULT_THRESHOLD, reason)


def paired_run(frozen, config):
    """Compare policies against identical recorded answers, with no model server."""
    from ytdl_core import recording
    from ytdl_core.decider import DeciderClassifier
    from ytdl_core.kev import KevClassifier

    data = json.loads(gzip.decompress(frozen.read_bytes()))
    for provider, classifier in (("decider", DeciderClassifier), ("kev", KevClassifier)):
        client = classifier(threshold=config.DECISION_DEFAULT_THRESHOLD)
        try:
            for case, answers in zip(data["cases"], data[provider], strict=True):
                artist, song, candidates = case
                policy = recording.resolve_catalogue
                results = []
                for resolver in (lambda *_: None, policy):
                    rows = [r for r, _, _ in rank_results(candidates, artist, song, None, config)]
                    with (
                        patch.object(recording, "_answers", side_effect=answers) as replayed,
                        patch.object(recording, "resolve_catalogue", resolver),
                    ):
                        best, _ = client.select(artist, song, rows)
                    if replayed.call_count != len(answers):
                        raise ValueError(f"Incompatible question count for {artist} / {song}")
                    results.append(best["id"] if best else "")
                yield (provider, artist, song, *results)
        finally:
            client.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, nargs="?", default=Path("downloads"))
    parser.add_argument("--index", type=Path, default=Path("artist-index.local.json"))
    parser.add_argument("--details", action="store_true")
    parser.add_argument("--paired", type=Path, help="Replay the frozen local answers (.json.gz)")
    parser.add_argument("--audit", type=Path, default=Path("auditoria_song/auditoria.csv"))
    args = parser.parse_args()
    config = Config()
    if args.audit.is_file():
        config.CATALOGUE_REFERENCES = load_references(args.audit)
    rules = Path(config.SELECTION_RULES_PATH)
    if rules.exists():
        config.SELECTION_RULES = load_rules(rules)
    if args.paired:
        for row in paired_run(args.paired, config):
            print(*row, sep="\t")
        return
    records = latest(args.folder)
    cases = {}
    failures = Counter()
    for pair, record in records.items():
        if record["status"] != "failed":
            continue
        candidates = record.get("candidates") or []
        code = record.get("failure_code")
        if candidates and code == "no_match":
            code = candidates[0].get("review") or code
        failures[code or "other"] += 1
        if code in TIES:
            cases[pair] = candidates
    needed = {r["id"] for rows in cases.values() for r in rows if r.get("dimensions")}
    catalogue = evidence(needed, args.index, cache_root() / "search")
    resolved = Counter()
    basis = Counter()
    for (artist, song), candidates in cases.items():
        best = replay(artist, song, candidates, catalogue, config)
        if best:
            resolved[candidates[0]["review"]] += 1
            why = best["_decision_comparison"]["result"]
            basis[why] += 1
            if args.details:
                print(artist, song, best["id"], best["title"], best.get("album"), why, sep="\t")
    print(
        json.dumps(
            dict(
                unique=len(records),
                failed=sum(failures.values()),
                reasons=failures,
                ties=len(cases),
                proposed=sum(resolved.values()),
                by_reason=resolved,
                basis=basis,
            ),
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
