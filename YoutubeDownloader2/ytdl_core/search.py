"""YouTube, YouTube Music API, iTunes catalog, SoundCloud, and Bandcamp search
orchestration, candidate scoring heuristic, and selection logic."""

from __future__ import annotations

import re
import threading
from concurrent.futures import Future, ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, Optional
from urllib.parse import quote_plus

import yt_dlp
from rapidfuzz import fuzz

from .adaptive import plan_queries
from .cache import caches
from .config import Config
from .matching import (
    compatible_title, credit_match, guest, media_id, platform, playlist_release_conflict, rule_key,
)
from .ratelimit import limiters
from .scorer import rank_results, score_youtube_result  # noqa: F401 — re-exported
from .utils import normalize_title, strip_featuring
from .ytdlp_options import apply_request_shaping

if TYPE_CHECKING:
    from rich.console import Console

    from .channels import ChannelTrust


def _failed(opts):
    event = opts.get("_search_error")
    if event is not None:
        event.set()


def build_search_query(artist: str, song: str, source: str) -> str:
    """
    Builds a structured search query tailored for specific streaming platforms.

    Args:
        artist: The name of the artist.
        song: The title of the song.
        source: The target platform identifier (e.g., 'youtube').

    Returns:
        A formatted query string.
    """
    if source == "youtube":
        return f"{artist} {song} official audio"
    return f"{song} {artist}"


def search_ytmusic_official(artist: str, song: str, opts: dict) -> list[dict]:
    """
    Queries the official YouTube Music catalog for verified audio tracks.

    Bypasses traditional user-generated videos (covers, remixes, speed-ups)
    by fetching directly from the internal YouTube Music songs library.

    Args:
        artist: The name of the artist.
        song: The title of the song.
        opts: Configuration options dictionary containing performance constraints.

    Returns:
        A list of standardized metadata dictionaries representing official tracks.
    """
    try:
        from ytmusicapi import YTMusic

        # The YouTube Music catalogue is a separate service from the search
        # extractor: it goes through ytmusicapi against Google's own API rather
        # than through yt-dlp. It still needs its own budget, and a batch adds
        # this call for every song.
        _pace_source("ytmusic_api", opts.get("config"))
        ytmusic = YTMusic()
        max_r = min(opts.get("max_results", 5), 5)
        query = f"{artist} {song}"
        search_results = ytmusic.search(query, filter="songs", limit=max_r)
        # Fall back to video catalog when the songs index returns fewer hits than expected.
        if len(search_results) < max_r:
            try:
                _pace_source("ytmusic_api", opts.get("config"))
                video_results = ytmusic.search(query, filter="videos", limit=max_r)
                search_results = search_results + video_results
            except Exception:
                _failed(opts)
    except Exception:
        _failed(opts)
        return []

    structured_results = []
    for track in search_results:
        video_id = track.get("videoId")
        if not video_id:
            continue

        artists = [a.get("name", "") for a in (track.get("artists") or []) if a.get("name")]
        channel_name = artists[0] if artists else "YouTube Music"

        structured_results.append(
            {
                "id": video_id,
                "url": f"https://www.youtube.com/watch?v={video_id}",
                "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
                "title": track.get("title", ""),
                "channel": channel_name,
                "uploader": channel_name,
                "artists": artists,
                "duration": track.get("duration_seconds") or 0,
                "thumbnail": track.get("thumbnails", [{}])[0].get("url")
                if track.get("thumbnails")
                else None,
                "album": (track.get("album") or {}).get("name"),
                "album_id": (track.get("album") or {}).get("id"),
                "artist_ids": [a["id"] for a in track.get("artists") or [] if a.get("id")],
                "year": track.get("year"),
                "view_count": 0,
                "_source": "ytmusic_api",
            }
        )
    return structured_results


def _pace_source(source: str, config: Optional[Config] = None) -> None:
    """Spend a token from *source*'s request budget before hitting it.

    Replaces the unconditional per-song sleep that used to run before every
    search. That sleep was both wasteful -- it fired even when the budget was
    empty -- and wrong, because it paced songs rather than requests: one song
    fires several extractions across several sources, and five songs firing in
    parallel multiplied the load five times over.
    """
    cfg = config or Config()
    if source == "youtube":
        limiters.bucket("youtube", cfg.YOUTUBE_RATE_PER_SECOND, burst=cfg.YOUTUBE_BURST).acquire()
    else:
        # Other providers get a shared, generous budget keyed by name, so a
        # second platform cannot be flooded by the first one's fan-out.
        limiters.bucket(f"search:{source}", cfg.YOUTUBE_RATE_PER_SECOND).acquire()


def search_source(query: str, source: str, opts: dict) -> list[dict]:
    """
    Extracts flat metadata entries from a specific scraper source using yt_dlp.

    Args:
        query: The raw text search query.
        source: The target source platform identifier ('youtube', 'soundcloud', 'bandcamp').
        opts: Network, proxy, and authentication options.

    Returns:
        A list of unverified candidate metadata entries.
    """
    max_r = opts.get("max_results", 5)
    prefix = {
        "youtube": f"ytsearch{max_r}",
        "soundcloud": f"scsearch{max_r}",
        "bandcamp": f"bcsearch{max_r}",
    }.get(source, f"ytsearch{max_r}")

    ydl_opts: Any = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "noplaylist": True,
    }
    apply_request_shaping(ydl_opts, opts.get("config"), for_scan=True)
    if opts.get("cookies_browser"):
        ydl_opts["cookiesfrombrowser"] = (opts["cookies_browser"],)
    if opts.get("cookies_file"):
        ydl_opts["cookiefile"] = str(opts["cookies_file"])
    if opts.get("proxy"):
        ydl_opts["proxy"] = opts["proxy"]

    _pace_source(source, opts.get("config"))

    try:
        with yt_dlp.YoutubeDL(ydl_opts) as ydl:
            info: Any = ydl.extract_info(f"{prefix}:{query}", download=False)
            if info and "entries" in info:
                return [e for e in info.get("entries", []) if e is not None]
    except Exception:
        _failed(opts)
    return []


def build_query_variants(
    artist: str,
    song: str,
    source: str,
    canonical_song: Optional[str] = None,
    extra_queries: Optional[list[str]] = None,
) -> list[str]:
    """
    Generates string variations of query inputs to increase search coverage.

    ``canonical_song`` is the recording title as spelled by MusicBrainz. When it
    differs from the requested title (diacritics, word order, ``"Cariñito Sin Mí"``
    vs ``"Cariñito Sin Mi"``) it is worth its own query: the user's list is
    hand-written from memory and organic YouTube search frequently ranks the
    correct upload below unrelated same-artist tracks.

    Args:
        artist: The name of the artist.
        song: The title of the song.
        source: The target platform identifier.
        canonical_song: Catalogue spelling of the title, when known.
        extra_queries: Additional caller-supplied query strings.

    Returns:
        A list of query string permutations, de-duplicated, order preserved.
    """
    if source != "youtube":
        queries = [f"{song} {artist}"]
    else:
        queries = [
            f"{artist} {song} official audio",
            f"{artist} - {song}",
            f"{artist} {song}",
        ]

    if canonical_song and canonical_song.strip() and canonical_song.strip() != song.strip():
        queries.append(f"{artist} {canonical_song}")
        queries.append(f"{artist} - {canonical_song}")

    for extra in extra_queries or []:
        cleaned = (extra or "").strip()
        if cleaned and cleaned not in queries:
            queries.append(cleaned)

    seen: set[str] = set()
    ordered: list[str] = []
    for query in queries:
        if query not in seen:
            seen.add(query)
            ordered.append(query)
    return ordered


def search_with_variants(
    artist: str,
    song: str,
    source: str,
    opts: dict,
    queries: Optional[list[str]] = None,
    executor: Optional[ThreadPoolExecutor] = None,
) -> list[dict]:
    """
    Gathers candidate tracks from every query permutation.

    Every query is fetched to completion before returning: the caller's
    ``max_results`` is a *presentation* budget, not a fetch budget. Truncating
    mid-fan-out lets the first variant ("official audio") consume the entire
    allowance, which is precisely the failure mode that hid the real recording
    of obscure catalogue tracks behind four organic results.

    The variants run **concurrently** but are collected in submission order.
    The coordinator merges source metadata deterministically before scoring.

    Args:
        artist: The name of the artist.
        song: The title of the song.
        source: The target source platform.
        opts: Configuration options dictionary.
        queries: Pre-built query list; defaults to ``build_query_variants``.
        executor: Optional pool to run in. Supplied by the pipeline so a batch
            does not build a nested pool per song per source.

    Returns:
        A list of unique track results, capped at the fetch budget.
    """
    max_results = max(1, int(opts.get("max_results", 5)))
    fetch_multiplier = max(1, int(opts.get("fetch_multiplier", 4)))
    min_per_query = max(1, int(opts.get("min_fetch_per_query", 10)))
    hard_cap = max(max_results, max_results * fetch_multiplier)

    query_list = queries or build_query_variants(artist, song, source)
    per_query_limit = max(min_per_query, -(-max_results // max(1, len(query_list))))
    variant_options = {**opts, "max_results": per_query_limit}

    def fetch(query):
        memo = opts.get("query_memo")
        if memo is None:
            return search_source(query, source, variant_options)
        key = (
            source,
            query,
            per_query_limit,
            str(opts.get("cookies_browser")),
            str(opts.get("cookies_file")),
            opts.get("proxy"),
        )

        def produce():
            failed = threading.Event()
            rows = search_source(query, source, dict(variant_options, _search_error=failed))
            return rows, failed.is_set()

        rows, failed = memo.run(key, produce, lambda pair: bool(pair[0]) and not pair[1])
        if failed:
            _failed(opts)
        return rows

    owned = None
    if executor is None and len(query_list) > 1 and opts.get("variant_fanout", 3) > 1:
        owned = ThreadPoolExecutor(max_workers=min(len(query_list), opts.get("variant_fanout", 3)))
    pool = executor or owned
    try:
        calls = (
            [pool.submit(fetch, q).result for q in query_list]
            if pool
            else [lambda q=q: fetch(q) for q in query_list]
        )
        batches = []
        for call in calls:
            try:
                batches.append(call())
            except Exception:
                _failed(opts)
                batches.append([])
        if "capture_rounds" in opts:
            opts["capture_rounds"].append(dict(queries=query_list, batches=batches, source=source, cap=hard_cap))
        cap = None if opts.get("global_fusion") else hard_cap
        return fuse_queries(query_list, batches, source, cap, opts.get("rrf_k", 30))
    finally:
        if owned:
            owned.shutdown()


def reciprocal_rank(hits, k):
    votes = {}
    for hit in hits:
        if not hit.get("query") or not hit.get("rank"):
            continue
        family = hit.get("source"), normalize_title(hit["query"].replace('"', ""))
        votes[family] = max(votes.get(family, 0), 1 / (max(1, k) + hit["rank"]))
    return sum(votes.values())


def fuse_queries(queries, batches, source, cap, k=30):
    """Reserve the top hit per query, then fill by reciprocal rank fusion."""
    rows: dict[str, dict] = {}
    heads = []

    for query, batch in zip(queries, batches, strict=True):
        for rank, item in enumerate(batch, 1):
            key = media_id(item) or f"anonymous-{len(rows)}"
            if rank == 1 and key not in heads:
                heads.append(key)
            row = rows.setdefault(key, {**item, "_source": source, "_hits": []})
            row["_hits"].append({"source": source, "query": query, "rank": rank})
    for row in rows.values():
        row["_rrf"] = reciprocal_rank(row["_hits"], k)
    if cap is None or len(rows) <= cap:
        return list(rows.values())
    order = sorted(rows, key=lambda key: rows[key]["_rrf"], reverse=True)
    keep = list(dict.fromkeys(heads + order))[:cap]
    return [rows[key] for key in keep]


def search_channel_tabs(
    song: str,
    channels: list[dict],
    opts: dict,
) -> list[dict]:
    """
    Search *inside* channels that previously delivered this artist.

    Channel upload listings are curated and stable, unlike organic search
    ranking, so for catalogue back-catalogue this reliably surfaces the label's
    own upload when keyword search returns nothing but the artist's other songs.

    Args:
        song: The title of the song.
        channels: ``{name, url}`` records from :class:`ChannelTrust`.
        opts: Network, proxy, and authentication options.

    Returns:
        A list of candidate metadata dictionaries (``_source="channel"``).
    """
    if not channels:
        return []

    max_r = max(1, int(opts.get("max_results", 5)))
    per_channel = max(3, -(-max_r // max(1, len(channels))))

    ydl_opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": True,
        "skip_download": True,
        "extract_flat": True,
        "noplaylist": True,
        "playlistend": per_channel,
    }
    if opts.get("cookies_browser"):
        ydl_opts["cookiesfrombrowser"] = (opts["cookies_browser"],)
    if opts.get("cookies_file"):
        ydl_opts["cookiefile"] = str(opts["cookies_file"])
    if opts.get("proxy"):
        ydl_opts["proxy"] = opts["proxy"]

    results: list[dict] = []
    seen: set[str] = set()
    for channel in channels:
        base = (channel.get("url") or "").rstrip("/")
        if not base:
            continue
        target = f"{base}/search?query={quote_plus(song)}"
        _pace_source("youtube", opts.get("config"))
        try:
            with yt_dlp.YoutubeDL(ydl_opts) as ydl:
                info: Any = ydl.extract_info(target, download=False)
                entries = (info or {}).get("entries") or []
                for entry in entries:
                    if not entry:
                        continue
                    video_id = entry.get("id") or entry.get("url")
                    if video_id and video_id in seen:
                        continue
                    if video_id:
                        seen.add(video_id)
                    entry = dict(entry)
                    entry["_source"] = "channel"
                    results.append(entry)
        except Exception:
            _failed(opts)
            continue
    return results


def search_ytmusic_album(artist: str, song: str, album: str, opts: dict) -> list[dict]:
    """
    Find the song by browsing its album in the official YouTube Music catalogue.

    Album tracklists are exact: no keyword ranking sits between us and the
    label's own upload. This is the only source that can answer "which video is
    the record label's master" for catalogue material, and it is what recovers
    the tracks that organic search ranks below the artist's *other* songs.

    Args:
        artist: The name of the artist.
        song: The title of the song.
        album: Album name from the catalogue reference.
        opts: Unused; kept for signature symmetry with the other sources.

    Returns:
        Validated YouTube Music album candidates.
    """
    if not album:
        return []
    try:
        from ytmusicapi import YTMusic

        ytmusic = YTMusic()
        _pace_source("ytmusic_api", opts.get("config"))
        albums = ytmusic.search(f"{album} {artist}", filter="albums", limit=3)
    except Exception:
        _failed(opts)
        return []

    target = normalize_title(strip_featuring(song))
    cfg = opts.get("config")
    rule = cfg.SELECTION_RULES.get(rule_key(artist, song), {}) if cfg else {}
    best_entry = None
    best_ratio = 0.0
    for album_result in albums or []:
        browse_id = album_result.get("browseId")
        if not browse_id:
            continue
        try:
            _pace_source("ytmusic_api", opts.get("config"))
            details = ytmusic.get_album(browse_id) or {}
            release = details.get("title") or album_result.get("title")
            if release and not compatible_title(album, release):
                continue
        except Exception:
            _failed(opts)
            continue
        for track in (details or {}).get("tracks") or []:
            title = track.get("title") or ""
            if not title:
                continue
            if rule.get("_playlist_recording") and playlist_release_conflict(
                {"title": title, "album": release}, rule
            ):
                continue
            credits = (
                track.get("artists") or details.get("artists") or album_result.get("artists") or []
            )
            if not compatible_title(song, title) or not any(
                credit_match(artist, a.get("name", "")) for a in credits
            ):
                continue
            ratio = fuzz.ratio(target, normalize_title(strip_featuring(title)))
            if ratio > best_ratio and track.get("videoId"):
                best_ratio = ratio
                best_entry = {
                    **track,
                    "artists": credits,
                    "album": release,
                    "album_id": browse_id,
                    "year": details.get("year") or album_result.get("year"),
                }

    if best_entry is None or best_ratio < 85:
        return []

    video_id = best_entry["videoId"]
    artists = [a.get("name", "") for a in best_entry.get("artists", []) if a.get("name")]
    channel = artists[0] if artists else "YouTube Music"
    return [
        {
            "id": video_id,
            "url": f"https://www.youtube.com/watch?v={video_id}",
            "webpage_url": f"https://www.youtube.com/watch?v={video_id}",
            "title": best_entry.get("title") or "",
            "channel": channel,
            "uploader": channel,
            "artists": artists,
            "duration": best_entry.get("duration_seconds") or 0,
            "view_count": 0,
            "album": best_entry["album"],
            "album_id": best_entry["album_id"],
            "year": best_entry["year"],
            "artist_ids": [a["id"] for a in best_entry["artists"] if a.get("id")],
            "_source": "ytmusic_album",
        }
    ]


def _dedup_results(results: list[dict], k=30) -> list[dict]:
    """Keep distinct recordings, combining observations of the same platform ID."""
    rows: dict[tuple[str, str], dict] = {}
    for item in results:
        source = item.get("_source", "youtube")
        key = platform(item), media_id(item) or f"anonymous-{len(rows)}"
        row = rows.setdefault(key, {**item, "_sources": [], "_hits": []})
        for observed in item.get("_sources") or [source]:
            if observed not in row["_sources"]:
                row["_sources"].append(observed)
        row["_source_count"] = len(row["_sources"])
        row["_hits"].extend(item.get("_hits") or [])
        if source in {"ytmusic_api", "ytmusic_album"}:
            previous = row.get("artists") or []
            current = item.get("artists") or []
            if (
                previous
                and current
                and not any(credit_match(a, b) for a in previous for b in current)
            ):
                row["_credit_conflict"] = True
            if row.get("_source") != "ytmusic_album":
                row["_source"] = source
            for field in ("artists", "album", "album_id", "year", "artist_ids", "artist_roles", "recording_id", "duration"):
                if item.get(field):
                    row[field] = item[field]
        for field in (
            "channel",
            "channel_url",
            "channel_id",
            "description",
            "duration",
            "language",
        ):
            if not row.get(field) and item.get(field):
                row[field] = item[field]
    for row in rows.values():
        if row["_hits"]:
            row["_rrf"] = reciprocal_rank(row["_hits"], k)
    return list(rows.values())


def global_fusion(results, k, caps):
    """Merge every vote before trimming. Keep catalogues and query leaders."""
    rows = _dedup_results(results, k)
    reserved, others = [], []
    for row in rows:
        hits = row["_hits"]
        if not hits or any(h.get("source") not in caps or h.get("rank") == 1 for h in hits):
            reserved.append(row)
        else:
            others.append(row)
    # Dedicated catalog hits never consume the scraper budget.
    used = sum(all(h.get("source") in caps for h in r["_hits"]) for r in reserved if r["_hits"])
    others.sort(key=lambda r: (-r["_rrf"], platform(r), media_id(r)))
    return reserved + others[:max(0, sum(caps.values()) - used)]


def merge_catalog(rows, tracks, artist, song, k):
    """Preserve a video's edition; fill a missing featured credit only on a verified ID."""
    observed = {media_id(r): r for r in rows if platform(r) == "youtube"}
    enriched = {}
    extras = []
    wanted = guest(song)
    who = normalize_title(artist)
    for track in tracks:
        current = observed.get(track["id"])
        if current:
            if (
                current.get("artist_ids")
                and track.get("artist_ids")
                and current["artist_ids"][0] != track["artist_ids"][0]
            ):
                # Do not replace a conflicting primary artist with the one requested.
                enriched[track["id"]] = dict(current, _credit_conflict=True)
                continue
            duration = current.get("duration")
            if (
                duration
                and track.get("duration")
                and abs(float(duration) - float(track["duration"])) > 5
            ):
                # A music video may be mapped to a different cut in the album.
                continue
            raw = current.get("title") or ""
            base = normalize_title(strip_featuring(track["title"]))
            plain = normalize_title(raw)
            if current.get("album") and normalize_title(current["album"]) != normalize_title(
                track.get("album") or ""
            ):
                continue
            if (
                wanted
                and guest(track["title"]) == wanted
                and not guest(raw)
                and duration
                and track.get("duration")
                and not current.get("_credit_conflict")
                and (not current.get("artists") or normalize_title(current["artists"][0]) == who)
                and track.get("artists")
                and normalize_title(track["artists"][0]) == who
                and plain in {base, f"{who} {base}", f"{base} {who}"}
                and base == normalize_title(strip_featuring(song))
            ):
                enriched[track["id"]] = dict(current, title=track["title"], _display_title=raw)
        if not current or not any(
            h.get("source") == "discography" for h in current.get("_hits", [])
        ):
            extras.append(dict(track, _hits=[dict(source="discography", query=song, rank=1)]))
    original = [enriched.get(media_id(r), r) if platform(r) == "youtube" else r for r in rows]
    return _dedup_results(original + extras, k), extras


def supplement_catalog(rows, artist, song, cfg, opts, cache=True, channel_trust=None):
    rule = cfg.SELECTION_RULES.get(rule_key(artist, song), {})
    local = cfg.ARTIST_INDEX.get(normalize_title(artist))
    if not (local or cfg.DEEP_SEARCH) or rule.get("youtube_id"):
        return rows
    from .discography import artist_catalog, catalog_hint, find_tracks

    ranked = rank_results(rows, artist, song, None, cfg, channel_trust=channel_trust)
    strong = None
    if ranked and ranked[0][1] >= cfg.SCORE_THRESHOLD_REJECT:
        first = ranked[0][0]
        if first.get("_confirmed"):
            return rows
        if (
            first.get("_artist_credit")
            and first.get("_title_similarity") == 1
            and not first.get("_edition_risk")
        ):
            if not local or not first.get("album"):
                return rows
            strong = first
    for offline in (True, False):
        if strong and not offline:
            break
        if (offline and not local) or (not offline and not cfg.DEEP_SEARCH):
            continue
        catalog = local if offline else artist_catalog(artist, cfg, cache=cache)
        tracks, note = find_tracks(catalog, song)
        if strong:
            # A release can have distinct music and video IDs. Consult only the
            # local index and stay on the same title, release and duration.
            tracks = [
                t
                for t in tracks
                if normalize_title(t["title"]) == normalize_title(song)
                and normalize_title(t.get("album") or "") == normalize_title(strong["album"])
                and abs(float(t["duration"]) - float(strong["duration"])) <= 5
                and t["id"] != media_id(strong)
            ]
            if not tracks:
                return rows
            note = f"Catalogue alternatives on the same release: {len(tracks)}"
        if not tracks:
            clue = catalog_hint(catalog, song, rule.get("album"))
            if clue and clue["kind"] in {"prefix", "reordered"}:
                note += f" · Posible título en catálogo: {clue['title']}"
                # A longer or shorter title is a clue for review, never a replacement.
                if clue["kind"] == "reordered":
                    tracks = clue["tracks"]
        if catalog.get("tracks") and not offline:
            cfg.ARTIST_REPERTOIRE[normalize_title(artist)] = sorted(
                {r["title"] for r in catalog["tracks"]}
            )
        if "catalog_notes" in opts:
            opts["catalog_notes"].append(note)
        if not tracks:
            continue
        if rule.get("album"):
            tracks = [
                r
                for r in tracks
                if normalize_title(r.get("album") or "") == normalize_title(rule["album"])
            ]
            if not tracks:
                continue
        rows, extra = merge_catalog(rows, tracks, artist, song, cfg.SEARCH_RRF_K)
        if "capture_catalog" in opts:
            opts["capture_catalog"].extend(extra)
        if not cfg.DEEP_SEARCH or any(
            score >= cfg.SCORE_THRESHOLD_REJECT
            for _, score, _ in rank_results(rows, artist, song, None, cfg)
        ):
            break
    return rows


def _lookup_video(video_id, cfg):
    """Read public metadata only. The caller still has to score the actual recording."""
    _pace_source("youtube", cfg)
    scan = {"quiet": True, "skip_download": True, "noplaylist": True, "no_warnings": True}
    apply_request_shaping(scan, cfg, for_scan=True)
    with yt_dlp.YoutubeDL(scan) as ydl:
        video = ydl.extract_info(f"https://www.youtube.com/watch?v={video_id}", download=False)
    if not video or video.get("id") != video_id:
        return None
    return dict(
        {k: video.get(k) for k in (
            "id", "title", "duration", "webpage_url", "channel", "channel_id", "channel_url",
            "album",
        )},
        _source="youtube",
    )


def _recover_audited_track(rows, artist, song, cfg, opts, rule, threshold, cache):
    reference = cfg.CATALOGUE_REFERENCES.get(rule_key(artist, song))
    if not reference or rule.get("youtube_id") or rule.get("accept"):
        return rows
    video_id, album = reference
    if (
        "youtube:" + video_id in rule.get("reject", [])
        or (rule.get("album") and normalize_title(rule["album"]) != album)
        or any(platform(r) == "youtube" and media_id(r) == video_id for r in rows)
    ):
        return rows
    ranked = rank_results(rows, artist, song, None, cfg, opts.get("min_duration"), opts.get("max_duration"))
    if ranked and ranked[0][1] >= threshold:
        return rows
    store = caches.get("search")
    key = store.make_key("audited-track-v1", video_id)
    entry = store.get_json(key) if cache else None
    if entry is None:
        try:
            entry = _lookup_video(video_id, cfg)
        except Exception:
            return rows
        if cache and entry:
            store.put_json(key, entry, cfg.SEARCH_CACHE_TTL)
    if not entry or entry.get("id") != video_id:
        return rows
    if "capture_catalog" in opts:
        opts["capture_catalog"].append(dict(entry))
    if opts.get("search_trace") is not None:
        opts["search_trace"]["catalogue_lookup"] = video_id
    return [*rows, dict(entry)]


def search_all_sources(
    artist: str,
    song: str,
    sources: list[str],
    opts: dict,
    mb_data: Optional[dict] = None,
    channel_trust: "Optional[ChannelTrust]" = None,
    config: Optional[Config] = None,
    executor: Optional[ThreadPoolExecutor] = None,
    cache: bool = True,
) -> list[dict]:
    """
    Executes concurrent cross-platform lookups across all requested streams.

    Injects, in addition to the requested sources:

    - the official YouTube Music API catalog (when YouTube is requested);
    - the YouTube Music album lookup, resolved from the reference title,
      which returns the label's own upload without any keyword search;
    - a channel-scoped search of channels that previously delivered this artist.

    Args:
        artist: The name of the artist.
        song: The title of the song.
        sources: List of target scraper backends requested by the pipeline.
        opts: Shared network, proxy, and operational configurations.
        mb_data: MusicBrainz metadata for this song, when available.
        channel_trust: Learned channel trust model, when available.
        config: Active configuration, used for fetch-budget defaults.
        executor: Optional shared pool. A batch passes one in so that a song does
            not build (and tear down) a fresh pool for every source it queries.
        cache: Set False to bypass the on-disk candidate cache.

    Returns:
        A unified, deduplicated list of candidate dictionaries.
    """
    cfg = config or Config()
    rule = cfg.SELECTION_RULES.get(rule_key(artist, song), {})
    if rule.get("_playlist_recording") and (pinned_id := rule.get("youtube_id")):
        notes = opts.get("catalog_notes")
        if not any(platform({"_source": source}) == "youtube" for source in sources):
            if notes is not None:
                notes.append("La grabación especificada requiere una fuente de YouTube.")
            return []
        if f"youtube:{pinned_id}" in rule.get("reject", []):
            if notes is not None:
                notes.append(f"El vídeo {pinned_id} está rechazado en las reglas de selección.")
            return []
        if opts.get("_sources_event"):
            opts["_sources_event"](["YouTube · ID"])
        try:
            entry = _lookup_video(pinned_id, cfg)
        except Exception:
            entry = None
        if not entry or media_id(entry) != pinned_id:
            if notes is not None:
                notes.append(f"No se pudo consultar el vídeo especificado ({pinned_id}).")
            return []
        return [dict(entry, album=rule.get("album") or entry.get("album"))]
    error = threading.Event()
    opts = {**opts, "_search_error": error, "rrf_k": cfg.SEARCH_RRF_K}
    all_results = []
    active_sources = list(sources)
    if "youtube" in active_sources and "ytmusic_api" not in active_sources:
        active_sources.append("ytmusic_api")

    canonical_song = None
    catalog_album = None
    if isinstance(mb_data, dict):
        canonical_song = mb_data.get("title") or None
        catalog_album = mb_data.get("album") or None

    catalog_album = rule.get("album") or catalog_album
    trace = opts.get("search_trace")
    threshold = opts.get("score_threshold")
    if threshold is None:
        threshold = cfg.SCORE_THRESHOLD_REJECT
    catalog_recording = mb_data.get("mb_id") if isinstance(mb_data, dict) else None
    from .discography import catalog_hint

    hint = (
        catalog_hint(cfg.ARTIST_INDEX.get(normalize_title(artist)), song, catalog_album)
        if "youtube" in active_sources and not rule.get("youtube_id")
        else None
    )

    def supplement(rows):
        if "youtube" not in active_sources:
            return rows
        rows = supplement_catalog(rows, artist, song, cfg, opts, cache, channel_trust)
        return _recover_audited_track(rows, artist, song, cfg, opts, rule, threshold, cache)

    known_channels: list[dict] = []
    if channel_trust is not None and "youtube" in active_sources:
        known_channels = list(
            channel_trust.channels_for_artist(artist, cfg.MAX_CHANNEL_SEARCHES) or []
        )

    store = caches.get("search")
    cache = cache and cfg.CACHE_ENABLED and store.enabled
    if not cache:
        opts.pop("query_memo", None)
    if cache and store.enabled:
        key = store.make_key(
            "rrf-adaptive-v10",
            (hint["kind"],hint["title"],hint["album"]) if hint else None,
            catalog_recording,
            threshold,
            opts.get("min_duration"),
            opts.get("max_duration"),
            {k: v for k, v in rule.items() if k != "history"},
            cfg.SEARCH_RRF_K,
            opts.get("min_fetch_per_query"),
            opts.get("fetch_multiplier"),
            opts.get("expanded"),
            artist.lower(),
            song.lower(),
            sorted(active_sources),
            canonical_song or "",
            catalog_album or "",
            [str(channel.get("url") or "") for channel in known_channels],
            int(opts.get("max_results", 0)),
        )
        hit = store.get_json(key)
        if isinstance(hit, list):
            if trace is not None:
                trace.update(hit[0].get("_refinement", {}) if hit else {})
                trace["cached"] = True
            if opts.get("_sources_event"):
                opts["_sources_event"](["Caché"])
            # Copies: callers annotate and mutate entries in place, and a cached
            # pool must not be changed by the run that happened to read it.
            return supplement([dict(entry) for entry in hit if isinstance(entry, dict)])

    qualifiers = " ".join(rule[k] for k in ("album", "edition") if rule.get(k))
    release_query = (
        [f'{artist} "{song}" {qualifiers}'] if rule.get("_playlist_recording") and qualifiers else []
    )
    youtube_queries = build_query_variants(artist, song, "youtube", canonical_song, release_query)
    variant_opts = {
        **opts,
        "variant_fanout": cfg.SEARCH_VARIANT_FANOUT,
        "global_fusion": True,
    }
    cap = max(1, int(opts.get("max_results", 5))) * max(1, int(opts.get("fetch_multiplier", 4)))
    caps = {src: cap for src in active_sources if src != "ytmusic_api"}

    def _run_variant_scrape(src: str) -> list[dict]:
        queries = youtube_queries if src == "youtube" else None
        # Only pass ``executor`` when the pipeline actually supplied one, so a
        # caller (or a test double) with the historical four-argument signature
        # keeps working unchanged.
        extra = {"executor": executor} if executor is not None and src == "youtube" else {}
        return search_with_variants(artist, song, src, variant_opts, queries=queries, **extra)

    owned: Optional[ThreadPoolExecutor] = None
    pool = executor
    if pool is None:
        owned = ThreadPoolExecutor(
            max_workers=max(1, len(active_sources)), thread_name_prefix="ytdl-search-source"
        )
        pool = owned

    try:
        futures: list[tuple[str, Future]] = []
        for src in active_sources:
            if src == "ytmusic_api":
                futures.append((src, pool.submit(search_ytmusic_official, artist, song, opts)))
            else:
                # The caller coordinates the shared pool. Only leaf requests run in it.
                if executor is None or src != "youtube":
                    futures.append((src, pool.submit(_run_variant_scrape, src)))
                else:
                    futures.append((src, Future()))

        if "youtube" in active_sources and catalog_album:
            futures.append(
                (
                    "ytmusic_album",
                    pool.submit(search_ytmusic_album, artist, song, catalog_album, opts),
                )
            )

        if known_channels:
            futures.append(
                ("channel", pool.submit(search_channel_tabs, song, known_channels, opts))
            )

        if opts.get("_sources_event"):
            opts["_sources_event"]([source for source, _ in futures])
        if executor is not None:
            for source, task in futures:
                if source == "youtube":
                    try:
                        task.set_result(_run_variant_scrape(source))
                    except Exception as exc:
                        task.set_exception(exc)

        # Merge source metadata deterministically, independently of network latency.
        for source, future in futures:
            try:
                source_results = future.result()
            except Exception:
                error.set()
                continue
            for pos, result in enumerate(source_results, 1):
                result = dict(result)
                result.setdefault("_source", source)
                capture = "capture_catalog" in opts and not result.get("_hits")
                result.setdefault("_hits", [{"source": source, "query": song, "rank": pos}])
                if capture:
                    opts["capture_catalog"].append(result)
                all_results.append(result)
    finally:
        if owned is not None:
            owned.shutdown(wait=True)

    deduped = global_fusion(all_results, cfg.SEARCH_RRF_K, caps)
    if "youtube" in active_sources:
        accepted = [
            code.split(":", 1)[1] for code in rule.get("accept", [])
            if re.fullmatch(r"youtube:[A-Za-z0-9_-]{11}", code)
        ]
        pinned = rule.get("youtube_id") or next(
            (media_id(r) for r in deduped if platform(r)=="youtube" and media_id(r) in accepted),
            accepted[-1] if accepted else None,
        )
        if pinned and not any(media_id(r) == pinned and platform(r) == "youtube" for r in deduped):
            # Resolve the preferred upload even when keyword search omitted it.
            try:
                entry = _lookup_video(pinned, cfg)
                if entry:
                    deduped.insert(0, entry)
                    if "capture_catalog" in opts:
                        opts["capture_catalog"].append(entry)
            except Exception:
                error.set()
        # A second pass is only useful if there is a conflict, low recall or a near tie.
        if not pinned and not error.is_set() and not opts.get("expanded"):
            preliminary = rank_results(
                [
                    dict(r, _reference_album=catalog_album, _reference_recording=catalog_recording)
                    for r in deduped
                ],
                artist,
                song,
                None,
                cfg,
                opts.get("min_duration"),
                opts.get("max_duration"),
                channel_trust=channel_trust,
            )
            plan = plan_queries(
                artist, song, preliminary, threshold, catalog_album, rule, youtube_queries, hint
            )
            if plan:
                more = search_with_variants(
                    artist,
                    song,
                    "youtube",
                    variant_opts,
                    queries=plan["queries"],
                    **({"executor": executor} if executor is not None else {}),
                )
                deduped = global_fusion(all_results + more, cfg.SEARCH_RRF_K, caps)
                before = {(platform(r), media_id(r)) for r in all_results}
                plan["added"] = sum((platform(r), media_id(r)) not in before for r in deduped)
                if trace is not None:
                    trace.update(plan)
                if deduped:
                    deduped[0]["_refinement"] = plan

    if cache and store.enabled and not error.is_set():
        negative = not deduped
        store.put_json(
            key,
            deduped,
            cfg.SEARCH_CACHE_NEGATIVE_TTL if negative else cfg.SEARCH_CACHE_TTL,
        )

    return supplement(deduped)


def print_candidates_table(
    scored: list[tuple[dict, int, dict]],
    artist: str,
    song: str,
    console: "Console",
    reject_threshold: int,
) -> None:
    from .cli.candidate_table import print_candidate_table

    print_candidate_table(scored, artist, song, console, reject_threshold)


def select_best_result(
    results: list[dict],
    artist: str,
    song: str,
    mb_duration_seconds: int | None,
    config: Config,
    console: Optional[Console],
    console_lock: Optional[threading.Lock],
    min_duration: int | None = None,
    max_duration: int | None = None,
    score_threshold: int | None = None,
    channel_trust: "Optional[ChannelTrust]" = None,
) -> tuple[dict | None, list[tuple[dict, int, dict]]]:
    """
    Evaluates candidates and isolates the highest-scoring matching track.

    Args:
        results: Unified inputs pool collected from all platforms.
        artist: Verified target artist string.
        song: Verified target song title string.
        mb_duration_seconds: Reference track duration, or None when the
            MusicBrainz reference is not trustworthy for this song.
        config: Shared parameters settings module instance.
        console: Rich text engine connection object.
        console_lock: Thread block lock object protecting stdout streams.
        min_duration: Minimum duration constraints parameter override.
        max_duration: Maximum duration constraints parameter override.
        score_threshold: Target matching floor scoring filter cutoff value.
        channel_trust: Learned channel trust model applied during scoring.

    Returns:
        A tuple with the best tracking map candidate (or None if disqualified) and the total scored list.
    """
    reject_threshold = (
        score_threshold if score_threshold is not None else config.SCORE_THRESHOLD_REJECT
    )

    scored = rank_results(
        results,
        artist,
        song,
        mb_duration_seconds,
        config,
        min_duration,
        max_duration,
        channel_trust,
    )

    if console is not None and scored:
        if console_lock:
            with console_lock:
                print_candidates_table(scored, artist, song, console, reject_threshold)
        else:
            print_candidates_table(scored, artist, song, console, reject_threshold)

    if not scored or scored[0][1] < reject_threshold:
        return None, scored

    first = scored[0][0]
    if first.get("_role_risk") or (first.get("_release_conflict") and not first.get("_required_recording")) or (
        first.get("_language_hint") and first.get("_edition_risk")
    ):
        return None, scored
    return scored[0][0], scored
