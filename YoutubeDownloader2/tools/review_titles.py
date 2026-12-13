"""Look for playlist attribution errors. Only produces review notes, never a download list."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from ytmusicapi import YTMusic

from ytdl_core.config import Config
from ytdl_core.discography import artist_catalog, find_tracks
from ytdl_core.matching import norm
from ytdl_core.scorer import rank_results
from ytdl_core.search import _pace_source
from ytdl_core.utils import strip_featuring


def title_key(title):
    return norm(strip_featuring(title))


def alternate_credits(artist, song, playlist, hits):
    """Only show a different artist if credited for this title AND known to the listener."""
    known = {norm(name): name for name in playlist}
    key = title_key(song)
    suggestions = {}
    for hit in hits:
        credits = hit.get("artists") or []
        if not credits or not credits[0].get("id") or not hit.get("videoId"):
            continue
        who = norm(credits[0].get("name"))
        if who == norm(artist) or who not in known or title_key(hit.get("title") or "") != key:
            continue
        original_name = known[who]
        entry = {
            "artist": original_name,
            "title": hit["title"],
            "url": f"https://www.youtube.com/watch?v={hit['videoId']}",
            "album": (hit.get("album") or {}).get("name"),
            "already_listed": any(title_key(t) == key for t in playlist[original_name]),
        }
        suggestions.setdefault(credits[0]["id"], entry)
    return sorted(suggestions.values(), key=lambda s: (not s["already_listed"], s["artist"]))


def review(api, cfg, playlist, artist, song, hints):
    catalog = artist_catalog(artist, cfg)
    tracks, note = find_tracks(catalog, song)
    ranking = rank_results(tracks, artist, song, None, cfg)
    matching = [r["url"] for r, score, _ in ranking if score >= cfg.SCORE_THRESHOLD_REJECT]
    listed = [
        a
        for a, titles in playlist.items()
        if norm(a) != norm(artist) and any(title_key(t) == title_key(song) for t in titles)
    ]
    queries = [song, *(f"{song} {hint}" for hint in hints), *(f"{a} {song}" for a in listed)]
    hits, failed = [], []
    for query in dict.fromkeys(queries):
        try:
            _pace_source("ytmusic_api", cfg)
            hits.extend(api.search(query, filter="songs", limit=35))
        except Exception:
            failed.append(query)
    return {
        "artist": artist,
        "song": song,
        "catalog": note,
        "same_artist": matching,
        "also_listed_under": listed,
        "other_credits_for_review_only": alternate_credits(artist, song, playlist, hits),
        "failed_searches": failed,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pending", type=Path, help="JSON mapping artists to unresolved titles")
    parser.add_argument("--playlist", type=Path, default=Path("song.json"))
    parser.add_argument("--hint", action="append", default=[], help="Extra genre or context query")
    args = parser.parse_args()
    requests = json.loads(args.pending.read_text(encoding="utf-8-sig"))
    playlist = json.loads(args.playlist.read_text(encoding="utf-8-sig"))
    api = YTMusic()
    cfg = Config()
    results = [
        review(api, cfg, playlist, artist, song, args.hint)
        for artist, titles in requests.items()
        for song in titles
    ]
    print(json.dumps(results, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
