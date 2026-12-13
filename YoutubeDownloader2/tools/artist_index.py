"""Build a reusable local index from saved YouTube Music album manifests."""

import argparse
import json
import re
from collections import defaultdict
from pathlib import Path

from ytdl_core.json_io import write_json_atomic
from ytdl_core.matching import norm


def manifests(directory):
    albums = []
    conflicts = set()
    for path in sorted(directory.glob("al-*")):
        album, year, _, tracks = json.loads(path.read_text(encoding="utf8"))
        if not album:
            continue
        by_id = defaultdict(set)
        for title, vid, credits, _, seconds, available in tracks:
            if available and title and vid and credits and seconds:
                by_id[vid].add(norm(title))
        conflicts.update(vid for vid, titles in by_id.items() if len(titles) > 1)
        albums.append((album, year, tracks))
    return albums, conflicts


def build_index(directory):
    groups = defaultdict(lambda: defaultdict(dict))
    albums, conflicts = manifests(directory)
    for album, year, tracks in albums:
        for title, vid, credits, _, seconds, available in tracks:
            if not (
                available
                and vid not in conflicts
                and title
                and seconds
                and credits
                and credits[0].get("id")
                and credits[0].get("name")
                and re.fullmatch(r"[A-Za-z0-9_-]{11}", vid or "")
            ):
                continue
            names = [c for c in credits if c.get("name")]
            artist = norm(names[0]["name"])
            groups[artist][names[0]["id"]][vid, norm(album)] = {
                "id": vid,
                "title": title,
                "album": album,
                "year": year,
                "artists": [c["name"] for c in names],
                "artist_ids": [c.get("id") for c in names],
                "duration": int(seconds),
            }
    # Homonyms need an explicit identity before a catalogue can be used.
    artists = {
        artist: dict(channel=channel, tracks=list(rows.values()))
        for artist, channels in groups.items()
        if len(channels) == 1
        for channel, rows in channels.items()
    }
    if not artists:
        raise ValueError("No usable album manifests")
    return {"version": 1, "artists": artists, "conflicting_ids": sorted(conflicts)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    index = build_index(args.directory)
    write_json_atomic(args.output, index)
    print(
        len(index["artists"]),
        "artists,",
        sum(len(a["tracks"]) for a in index["artists"].values()),
        "tracks",
    )
