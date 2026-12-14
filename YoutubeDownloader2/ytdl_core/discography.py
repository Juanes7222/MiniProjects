"""Artist-level YouTube Music lookup for unresolved requests."""

from __future__ import annotations

import json
import re
import threading
from collections import Counter

from ytmusicapi import YTMusic

from .cache import caches
from .matching import VERSION_WORDS, combined_track, guest, norm
from .utils import strip_featuring

# Concurrent songs for an artist should only trigger a single catalogue scan.
_locks = [threading.Lock() for _ in range(64)]
_MAX_RELEASES = 40
_LIVE = re.compile(r"\s*(?:\((?:en vivo|live)\)|[-–—]\s*(?:en vivo|live))\s*$", re.I)
_MEDLEY = re.compile(r"\b(?:medley|popurri|potpourri)\b")


def load_index(path):
    data = json.loads(path.read_text(encoding="utf8"))
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or not isinstance(data.get("artists"), dict)
    ):
        raise ValueError("Invalid artist index")
    for artist, catalog in data["artists"].items():
        if not isinstance(catalog, dict) or not catalog.get("channel") or not catalog.get("tracks"):
            raise ValueError(f"Invalid artist {artist}")
        for row in catalog["tracks"]:
            if not (
                isinstance(row, dict)
                and row.get("title")
                and row.get("artists")
                and norm(row["artists"][0]) == artist
                and row.get("artist_ids")
                and row["artist_ids"][0] == catalog["channel"]
                and re.fullmatch(r"[A-Za-z0-9_-]{11}", row.get("id") or "")
                and isinstance(row.get("duration"), int)
                and row["duration"] > 0
            ):
                raise ValueError(f"Invalid track for {artist}")
            url = f"https://www.youtube.com/watch?v={row['id']}"
            row.update(
                _source="ytmusic_album",
                url=url,
                webpage_url=url,
                channel_id=catalog["channel"],
                channel=row["artists"][0],
            )
        catalog["titles"] = sorted({r["title"] for r in catalog["tracks"]})
    return data["artists"]


def _read_artist(artist, cfg):
    from .search import _pace_source

    api = YTMusic()

    def request(fn, *args, **kwargs):
        _pace_source("ytmusic_api", cfg)
        return fn(*args, **kwargs)

    matches = {
        row["browseId"]
        for row in request(api.search, artist, filter="artists", limit=10)
        if norm(row.get("artist")) == norm(artist) and row.get("browseId")
    }
    if len(matches) != 1:
        return {"issue": "Ambiguous artist" if matches else "Artist not found"}
    channel = matches.pop()
    profile = request(api.get_artist, channel)
    releases = {}
    for section in ("albums", "singles"):
        group = profile.get(section) or {}
        entries = group.get("results") or []
        if group.get("params"):
            entries = request(
                api.get_artist_albums, group["browseId"], group["params"], limit=_MAX_RELEASES + 1
            )
        for release in entries:
            if release.get("browseId"):
                releases[release["browseId"]] = release

    tracks = []
    incomplete = len(releases) > _MAX_RELEASES
    for album_id in list(releases)[:_MAX_RELEASES]:
        try:
            album = request(api.get_album, album_id)
            if not album.get("tracks"):
                incomplete = True
                continue
        except Exception:
            incomplete = True
            continue
        for track in album["tracks"]:
            credits = track.get("artists") or []
            if not credits or credits[0].get("id") != channel:
                continue
            if norm(credits[0].get("name")) != norm(artist):
                continue
            vid = track.get("videoId")
            if not vid or not track.get("title") or track.get("isAvailable") is False:
                continue
            url = f"https://www.youtube.com/watch?v={vid}"
            tracks.append(
                {
                    "id": vid,
                    "title": track["title"],
                    "artists": [a["name"] for a in credits if a.get("name")],
                    "artist_ids": [a["id"] for a in credits if a.get("id")],
                    "channel": credits[0]["name"],
                    "channel_id": channel,
                    "duration": track.get("duration_seconds") or 0,
                    "album_id": album_id,
                    "album": album.get("title"),
                    "year": album.get("year"),
                    "url": url,
                    "webpage_url": url,
                    "_source": "ytmusic_album",
                }
            )
    return {
        "tracks": tracks,
        "channel": channel,
        "releases": min(len(releases), _MAX_RELEASES),
        "incomplete": incomplete or not tracks,
    }


def artist_catalog(artist, cfg, cache=True):
    store = caches.get("discography")
    key = store.make_key("lead-v1", norm(artist))
    with _locks[hash(key) % len(_locks)]:
        if cache and store.enabled:
            saved = store.get_json(key)
            if saved is not None:
                return saved
        try:
            data = _read_artist(artist, cfg)
        except Exception:
            return {"issue": "Artist catalogue unavailable"}
        if cache and store.enabled and data.get("tracks") and not data.get("incomplete"):
            store.put_json(key, data, cfg.CATALOG_CACHE_TTL)
        return data


def find_tracks(catalog, song):
    """Only full track titles enter ranking. Related releases are diagnostic hints."""
    if catalog.get("issue"):
        return [], catalog["issue"]
    wanted = norm(song)
    exact, live = [], []
    medley = album = None
    for row in catalog["tracks"]:
        title = norm(row["title"])
        if title == wanted:
            exact.append(row)
        elif norm(_LIVE.sub("", row["title"])) == wanted:
            live.append(row)
        elif (_MEDLEY.search(title) and f" {wanted} " in f" {title} ") or combined_track(
            row["title"], song
        ):
            medley = f"{row['title']} ({row['id']})"
        if norm(_LIVE.sub("", row.get("album") or "")) == wanted:
            album = row["album"]
    rows = exact + live
    if rows:
        note = f"Catalogue title matches: {len(rows)}"
    elif medley:
        note = f"Part of medley: {medley}"
    elif album:
        note = f"Album title: {album}"
    else:
        note = "No matching track in scanned releases"
    if catalog.get("incomplete"):
        note += " (partial scan)"
    return rows, note


def catalog_hint(catalog, song, album=None):
    """Return a single unambiguous search clue. Never rewrite the request or its rules."""
    if not catalog or catalog.get("issue"):
        return None
    wanted = norm(strip_featuring(song))
    words = wanted.split()
    if not words or re.search(r"\s[/+]\s", song):
        return None
    guest_name = guest(song)
    matches = []
    for row in catalog["tracks"]:
        if album and norm(row.get("album") or "") != norm(album):
            continue
        title = row["title"]
        if (
            guest_name
            and guest(title) != guest_name
            and not any(norm(name) == guest_name for name in row.get("artists", []))
        ):
            continue
        key = norm(strip_featuring(title))
        if key == wanted:
            matches.append((0, key, row))
            continue
        base = norm(_LIVE.sub("", strip_featuring(title)))
        if (
            _MEDLEY.search(key)
            or re.search(r"\s[/+]\s", title)
            or re.search(
                r"\b(?:split track|backing track|sin voz|pistas?|karaoke|instrumentales?|remaster\w*)\b",
                norm(title + " " + (row.get("album") or "")),
            )
            or re.findall(r"\d+", base) != re.findall(r"\d+", wanted)
            or set(VERSION_WORDS.findall(base)) != set(VERSION_WORDS.findall(wanted))
        ):
            continue
        actual = base.split()
        if base == wanted:
            matches.append((1, base, row))
        elif min(len(words), len(actual)) >= 2 and not guest_name:
            if len(words) == len(actual) and Counter(words) == Counter(actual):
                matches.append((2, base, row))
            elif len(words) != len(actual):
                short, long = sorted((words, actual), key=len)
                if (
                    len(short) >= 3
                    and len(long) <= 2 * len(short)
                    and long[: len(short)] == short
                    and len(" ".join(short)) >= 10
                ):
                    matches.append((3, base, row))
    if not matches:
        return None
    best = min(m[0] for m in matches)
    choices = [(key, row) for priority, key, row in matches if priority == best]
    if len({key for key, _ in choices}) != 1:
        return None
    tracks = [row for _, row in choices]
    releases = {norm(r.get("album") or "") for r in tracks}
    title = min((r["title"] for r in tracks), key=lambda t: (len(t), t))
    if best == 0 and (len(releases) != 1 or "" in releases) and norm(title) == norm(song):
        return None
    return dict(
        title=title,
        album=tracks[0].get("album") if len(releases) == 1 else None,
        kind=("exact", "live", "reordered", "prefix")[best],
        tracks=tracks,
    )
