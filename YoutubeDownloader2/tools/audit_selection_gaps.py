"""Run offline counterexamples to the recording selector. No media or API requests."""

from __future__ import annotations

import json
from collections import Counter
from itertools import permutations
from unittest.mock import patch

from ytdl_core.config import Config
from ytdl_core.fingerprint import _score_matches
from ytdl_core.jev import JevClassifier
from ytdl_core.recording import PERFORMER
from ytdl_core.scorer import rank_results
from ytdl_core.search import _dedup_results, fuse_queries

ARTIST = "Marcos Witt"
SONG = "De Gloria En Gloria"


def candidate(key, **changes):
    return {
        "id": key,
        "title": SONG,
        "artists": [ARTIST],
        "artist_ids": ["example-main"],
        "channel": ARTIST,
        "album": "Tú y Yo (En Vivo)",
        "duration": 234,
        "_source": "ytmusic_api",
        **changes,
    }


def catalog_sample():
    """Track metadata observed on the Marcos Witt artist page. No duration reference."""
    records = [
        ("E_ryat31qT8", "De Gloria en Gloria", "Tú y Yo (En Vivo)", "1991", 234),
        ("ZcfuYKWpM0Q", "De Gloria en Gloria (主の栄光をあおぎ)", "Tú y Yo (Japonés)", "1997", 234),
        ("qTZKjZdA0JE", "De Gloria en Gloria", "Instrumento de Adoración III", "1991", 235),
        ("TZNm3f63h8A", "De Gloria en Gloria", "Lo Mejor de Marcos Witt I", "1994", 148),
        ("weT0GESfRbk", "De gloria en gloria", "Lo Mejor de Instrumentales", "1998", 244),
    ]
    return [
        candidate(
            key,
            title=title,
            album=album,
            year=year,
            duration=duration,
            _source="ytmusic_album",
            artist_ids=["UC3mtHD1HICCpqgEfPVN5qoA"],
        )
        for key, title, album, year, duration in records
    ]


def simulate(rows, *, artist_answer="requested", title_answer=0.98):
    cfg = Config()
    client = JevClassifier(threshold=cfg.DECISION_DEFAULT_THRESHOLD)
    ranked = rank_results(rows, ARTIST, SONG, None, cfg)
    calls = []

    def answers(state, questions, model):
        calls.append(list(questions))
        result = {}
        for key, question in questions.items():
            if key.endswith("::song"):
                result[key] = {"noul": title_answer}
            else:
                options = question["criteria"]
                # When asked about other attributes, simulate lack of evidence.
                answer = artist_answer if set(options) == set(PERFORMER) else "unknown"
                result[key] = {"probabilities": {k: float(k == answer) for k in options}}
        return result

    with patch.object(client, "_evaluate", side_effect=answers):
        selected, _ = client.select(ARTIST, SONG, [r for r, _, _ in ranked])
    return {
        "scores": {r["id"]: score for r, score, _ in ranked},
        "selected": selected and selected["id"],
        "decision_score": round(selected["_decision_score"], 5) if selected else None,
        "questions": calls,
    }


def main():
    cfg = Config()
    regular = candidate("regular")
    alternate = candidate("other_release", album="Tú y Yo (Japonés)")
    guest = candidate(
        "guest",
        artists=["Otra Voz", ARTIST],
        artist_ids=["example-other", "example-main"],
        channel="Otra Voz",
    )
    different_guest = candidate("different_guest", title=SONG + " (feat. Otra Voz)")
    requested = SONG + " (feat. Invitado Específico)"
    wrong_guest = rank_results([different_guest, regular], ARTIST, requested, None, cfg)

    def fingerprint(hits):
        return _score_matches(hits, ARTIST, SONG, cfg, None)

    first = fuse_queries(["first"], [[regular]], "youtube", 5)
    second = fuse_queries(["second"], [[regular]], "youtube", 5)
    merged = _dedup_results(first + second)[0]
    editions = catalog_sample()[:4]
    winners = Counter(
        simulate([dict(row) for row in order])["selected"] or "abstained"
        for order in permutations(editions)
    )
    report = {
        "simulated_model": {
            "catalog": simulate(catalog_sample()),
            "catalog_reversed": simulate(catalog_sample()[::-1]),
            "four_editions_wins_by_id": winners,
            "alternate_first": simulate([alternate, regular]),
            "regular_first": simulate([regular, alternate]),
            "unknown_lead": simulate([guest], artist_answer="unknown"),
            "weak_title": simulate([regular], title_answer=0.25),
        },
        "requested_guest_heuristic": {r["id"]: score for r, score, _ in wrong_guest},
        "simulated_acoustid": {
            "backing": fingerprint([(0.98, "backing", SONG + " (Pista)", ARTIST)]),
            "remix": fingerprint([(0.98, "remix", SONG + " (Remix)", ARTIST)]),
            "conflict": fingerprint(
                [
                    (0.99, "different", "Otro tema", "Otro artista"),
                    (0.85, "possible", SONG, ARTIST),
                ]
            ),
        },
        "two_search_rounds": {
            "hits": len(merged["_hits"]),
            "first_rrf": first[0]["_rrf"],
            "second_rrf": second[0]["_rrf"],
            "merged_rrf": merged["_rrf"],
        },
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
