"""Diagnóstico local de búsqueda y selección. Ejecutar con python -m tools.audit_selection."""

from __future__ import annotations

import json
import re
import statistics
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import current_thread
from time import perf_counter_ns
from unittest.mock import patch

from rapidfuzz import fuzz

from ytdl_core import decision_questions as dq
from ytdl_core import search
from ytdl_core.cli.inputs import songs_from_json
from ytdl_core.config import Config
from ytdl_core.jev import JevClassifier
from ytdl_core.recording import PERFORMER, questions_for
from ytdl_core.scorer import rank_results
from ytdl_core.utils import normalize_title

ROOT = Path(__file__).resolve().parents[1]
FILES = (
    "playlists/abuela.json",
    "song.json",
    "playlists/song2.json",
    "playlists/song3.json",
    "playlists/song4.json",
)
CFG = Config()


def catalog() -> dict[str, list[str]]:
    groups: dict[str, dict[str, str]] = defaultdict(dict)
    for filename in FILES:
        data = songs_from_json(ROOT / filename)
        for artist, titles in data.items():
            for title in titles:
                key = normalize_title(title)
                if key:
                    groups[artist].setdefault(key, title)
    return {artist: list(group.values()) for artist, group in groups.items()}


def upload(artist: str, title: str) -> dict:
    return dict(title=title, channel=f"{artist} - Topic", duration=210, _source="youtube")


def compare_titles(groups: dict[str, list[str]]) -> dict:
    """Compara títulos de la lista, sin asumir que sean grabaciones distintas."""
    counts: Counter[str] = Counter()
    for artist, titles in groups.items():
        tokens = {s: set(normalize_title(s).split()) for s in titles}
        for song in titles:
            for longer in titles:
                if not tokens[song] < tokens[longer]:
                    continue
                counts["pairs"] += 1
                rows = rank_results(
                    [upload(artist, longer), upload(artist, song)], artist, song, None, CFG
                )
                scores = {row["title"]: score for row, score, _ in rows}
                if rows[0][0]["title"] == song and rows[0][1] >= CFG.SCORE_THRESHOLD_REJECT:
                    counts["exact_selected_overall"] += 1
                if min(scores.values()) <= dq.HARD_REJECT_SCORE:
                    counts["with_rejection"] += 1
                    continue
                if scores[song] == scores[longer]:
                    counts["ties"] += 1
                if rows[0][0]["title"] == song:
                    counts["exact_first"] += 1
                # Experimento aislado. El título aquí no contiene el nombre del intérprete.
                best = max(
                    scores,
                    key=lambda t: (
                        scores[t],
                        fuzz.ratio(normalize_title(song), normalize_title(t)),
                    ),
                )
                if best == song:
                    counts["exact_first_with_tiebreak"] += 1
    return dict(counts)


def nested_submissions() -> int:
    """Cuenta tareas hijas sin arriesgar un bloqueo en el único hilo disponible."""
    nested = []

    class ObservedPool(ThreadPoolExecutor):
        def submit(self, fn, /, *args, **kwargs):
            if current_thread().name.startswith("audit-search"):
                nested.append(fn)
                raise RuntimeError("Se evitó el envío recursivo")
            return super().submit(fn, *args, **kwargs)

    with (
        ObservedPool(max_workers=1, thread_name_prefix="audit-search") as pool,
        patch.object(search, "search_source", return_value=[]),
        patch.object(search, "search_ytmusic_official", return_value=[]),
    ):
        search.search_all_sources("A", "B", ["youtube"], {}, executor=pool, cache=False)
    return len(nested)


def search_probes() -> dict:
    def batch(query, source, opts):
        return [{"id": f"{query}/{i}"} for i in range(opts["max_results"])]

    queries = search.build_query_variants("Barak", "Espíritu Santo", "youtube")
    opts = {
        "max_results": CFG.DEFAULT_MAX_RESULTS,
        "fetch_multiplier": CFG.FETCH_MULTIPLIER,
        "min_fetch_per_query": CFG.MIN_FETCH_PER_QUERY,
    }
    with patch.object(search, "search_source", side_effect=batch):
        rows = search.search_with_variants("Barak", "Espíritu Santo", "youtube", opts)
    counts = Counter(r["id"].split("/")[0] for r in rows)

    def dedup(ids: str):
        items = [dict(id=i, title="Y" if i == "C" else "X", channel="Z", duration=210) for i in ids]
        try:
            merged = search._dedup_results(items)
        except IndexError:
            return "IndexError"
        return {row["id"]: row.get("_source_count") for row in merged}

    return {
        "nested_submissions_blocked": nested_submissions(),
        "kept_per_variant": [counts[q] for q in queries],
        "dedup_ABB": dedup("ABB"),
        "dedup_ABCB": dedup("ABCB"),
    }


def alias_only(song: str, title: str) -> bool:
    """Señal de revisión cuando solo coincide un título entre paréntesis."""
    wanted = normalize_title(song)
    match = re.fullmatch(r"(.+?)\s*[(]([^()]+)[)]\s*", title)
    return bool(
        match and normalize_title(match[2]) == wanted and normalize_title(match[1]) != wanted
    )


def edition_probe() -> dict:
    """Contraste controlado de dos títulos publicados, con canal y duración fijos."""
    artist, song = "Marcos Witt", "De Gloria En Gloria"
    titles = {
        "0O2XfbxNIPc": "De Glória em Glória (De Gloria en Gloria)",
        "E_ryat31qT8": "De Gloria en Gloria",
    }
    raw = [
        dict(id=vid, title=t, channel="Marcos Witt Oficial", duration=235, _source="youtube")
        for vid, t in titles.items()
    ]

    def compare(pool):
        rows = rank_results(pool, artist, song, None, CFG)
        viable = [r for r, sc, _ in rows if sc >= CFG.SCORE_THRESHOLD_REJECT]
        compatible = [r for r in viable if not alias_only(song, r["title"])]
        return {
            "scores": {r["id"]: sc for r, sc, _ in rows},
            "heuristic": viable[0]["id"] if viable else None,
            "with_alias_review": compatible[0]["id"] if compatible else "review",
        }

    return {"both": compare(raw), "reversed": compare(raw[::-1]), "alias_alone": compare(raw[:1])}


def decision_probes() -> dict:
    artist, song = "Barak", "Espíritu Santo"
    raw = [upload(artist, song), upload(artist, "Ven Espíritu Santo")]
    ranked = rank_results(raw, artist, song, None, CFG)
    out: dict = {"scores": {r["title"]: score for r, score, _ in ranked}}
    for label, channel, gate in (("fan", "Barak Fans", 0.01), ("topic", "Barak - Topic", 1.0)):
        entry = {**upload(artist, song), "channel": channel}
        row, _, _ = rank_results([entry], artist, song, None, CFG)[0]
        model = JevClassifier(threshold=CFG.DECISION_DEFAULT_THRESHOLD)
        answers = {
            "candidate_0::song": {"noul": gate},
            "candidate_0::artist": {
                "probabilities": {opt: float(opt == "requested") for opt in PERFORMER}
            },
        }
        with patch.object(model, "_evaluate", return_value=answers):
            best, rows = model.select(artist, song, [row])
        judged = rows[0][0]
        out[label] = {
            "mock_gate": gate,
            "shield": judged.get("_decision_shielded", False),
            "selected": best is not None,
            "probability": judged.get("_decision_probability"),
        }
    out["minimum_questions_for_four"] = 4 * len(
        questions_for({"title": song, "_main_title": song}, dq.TYPESAFE_DIALECT, {})
    )
    return out


def timing(groups: dict[str, list[str]]) -> dict:
    artist = max(groups, key=lambda key: len(groups[key]))
    titles = groups[artist][:40]
    pool = [upload(artist, t) for t in titles]
    samples = []
    for _ in range(6):
        for title in titles:
            start = perf_counter_ns()
            rank_results(pool, artist, title, None, CFG)
            samples.append((perf_counter_ns() - start) / 1e6)
    samples = samples[len(titles) :]  # Descartar una vuelta de calentamiento.
    return {
        "pool": len(titles),
        "runs": len(samples),
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(statistics.quantiles(samples, n=100)[94], 3),
    }


def history() -> dict | None:
    path = ROOT / "downloads" / CFG.STATE_FILE
    if not path.is_file():
        return None
    downloads = json.loads(path.read_text(encoding="utf-8-sig"))["downloads"]
    records = list(downloads.values())
    present = [r for r in records if r.get("status") in ("downloaded", "verified")]
    review = {}
    for key, row in downloads.items():
        if row.get("status") not in ("downloaded", "verified") or row.get("fingerprint_verified"):
            continue
        title = row.get("source_title") or ""
        song = key.partition("::")[2]
        if not song or not title:
            continue
        terms = {"pista", "karaoke", "medley", "cover", "instrumental", "playback"}
        extra = set(normalize_title(title).split()) - set(normalize_title(song).split())
        weak = fuzz.token_set_ratio(normalize_title(song), normalize_title(title)) < 64
        if alias_only(song, title) or extra & terms or weak:
            review[key] = title
    return {
        "entries": len(records),
        "methods": dict(Counter(r.get("selection_method", "?") for r in records)),
        "providers": dict(Counter(r.get("decision_provider", "?") for r in records)),
        "downloaded_or_verified": len(present),
        "at_or_above_current_skip_threshold": sum(
            (r.get("heuristic_score") or 0) >= CFG.SCORE_THRESHOLD_SKIP_FINGERPRINT for r in present
        ),
        "fingerprint_confirmed": sum(bool(r.get("fingerprint_verified")) for r in present),
        "manual_review_suggestions": review,
    }


def main() -> None:
    groups = catalog()
    audit = {
        "titles": sum(map(len, groups.values())),
        "same_artist": compare_titles(groups),
        "de_gloria_en_gloria": edition_probe(),
        "search": search_probes(),
        "decision_with_simulated_answers": decision_probes(),
        "warm_ranking": timing(groups),
        "local_history": history(),
    }
    print(json.dumps(audit, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
