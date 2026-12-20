"""Evidence shared by search, scoring, decision and verification."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from rapidfuzz import fuzz

from .utils import normalize_title as norm, strip_featuring, remove_matching_noise

YOUTUBE = {"youtube", "ytmusic_api", "ytmusic_album", "channel"}
VERSION_WORDS = re.compile(
    r"\b(?:en vivo|live|acoustic|acustic[oa]|karaoke|instrumental|remix|medley|pista|cover|popurri|playback|radio edit)\b"
)
_DECORATION = re.compile(
    r"\b(?:(?:version )?remasterizad[oa](?: \d{4})?|video off?icial|audio oficial|official lyric video|video con letra|video lyric|lyric video|lyrics?|con letra|remaster(?:izad[oa])?(?: \d{4})?)\b"
)
_QUOTES = str.maketrans({c: " " for c in '"“”«»„'})
_HASHTAGS = re.compile(r"(?:\s+#[\w-]+)+\s*$")
_SEPARATOR = re.compile(r"\s*\|\s*|\s+[-–—]\s+")
_ALBUM_FIELD = re.compile(r"\s*(?:del\s+)?[áa]lbum(?:\s*:\s*|\s+)\S.*", re.I)
_FEATURE = re.compile(r"\s+(?:feat(?:uring)?|ft)\.?\s+", re.I)


@lru_cache(maxsize=4096)
def title_fields(artist, title):
    """Split display fields without discarding any text from the edition/credit checks."""
    clean = _HASHTAGS.sub("", title.translate(_QUOTES)).strip()
    parts = _SEPARATOR.split(clean)
    album_field = len(parts) > 1 and bool(_ALBUM_FIELD.fullmatch(parts[-1]))
    if album_field:
        parts.pop()
    if len(parts) > 1 and norm(parts[-1]) in {
        "audio",
        "music video",
        "video oficial",
        "video official",
    }:
        parts.pop()
    if (
        len(parts) >= 3
        and norm(parts[-2])
        in {"video oficial", "video official", "official video", "audio oficial"}
        and re.fullmatch(r"\w+(?: \w+)? (?:live|en vivo)", norm(parts[-1]))
    ):
        # Explicit video label followed by a concert series. Its live marker
        # remains visible on the raw title for scoring and edition comparison.
        parts = parts[:-2]
    # An artist-first credit block ends at the field separator, not at the end
    # of the video title. Never turn a guest into the lead by dropping this block.
    if len(parts) > 1:
        lead = _FEATURE.split(parts[0], maxsplit=1)
        if len(lead) == 2 and norm(lead[0]) == norm(strip_featuring(artist)):
            parts.pop(0)
    return " - ".join(parts), album_field


def track_with_album_field(artist, song, title, duration):
    """An explicit track field followed by release metadata, not a whole album."""
    if not 0 < duration <= 720:
        return False
    fields, album_field = title_fields(artist, title)
    return (
        album_field
        and norm(fields) != norm(artist)
        and title_parts(artist, fields)[0] == norm(strip_featuring(song))
    )


def combined_track(title, song, artist=""):
    """A slash or plus separating complete titles denotes a combined recording."""
    if not ("/" in title or "+" in title) or re.search(r"\s+[/+]\s+", song):
        return False
    parts = re.split(r"\s+[/+]\s+", title)
    # A slash is also used between title and performer in upload captions.
    names = [title_parts(artist, part)[0] for part in parts]
    titles = [part for part in names if part and part != norm(strip_featuring(artist))]
    return len(titles) > 1 and norm(song) in titles


def platform(row):
    source = row.get("_source") or row.get("source") or "youtube"
    return "youtube" if source in YOUTUBE else source


def media_id(row):
    if row.get("id"):
        return str(row["id"])
    if row.get("final_candidate_id"):
        return str(row["final_candidate_id"])
    url = urlparse(row.get("webpage_url") or row.get("url") or "")
    if platform(row) == "youtube":
        return (parse_qs(url.query).get("v") or [url.path.rstrip("/").split("/")[-1]])[0]
    return url.geturl()


def rule_key(artist, song):
    return f"{norm(artist)}::{norm(song)}"


def _edition_text(value):
    text = norm(value)
    text = re.sub(r"\b(?:en vivo|en directo)\b", "live", text)
    return re.sub(r"\b(?:unplugged|acustica)\b", "acustico", text)


def playlist_release_conflict(row, rule):
    """Check explicit constraints against a candidate or a saved download."""
    if rule.get("youtube_id"):
        if platform(row) != "youtube" or media_id(row) != rule["youtube_id"]:
            return "wrong_id"
        return None
    if rule.get("album") and norm(row.get("album") or "") != norm(rule["album"]):
        return "unconfirmed_album"
    if rule.get("edition"):
        wanted = f" {_edition_text(rule['edition'])} "
        if not any(wanted in f" {_edition_text(value)} " for value in (
            row.get("matched_title") or row.get("title") or "", row.get("album") or ""
        )):
            return "requested_version_absent"
    return None


def load_rules(path: Path) -> dict:
    rules = {}
    for key, record in json.loads(path.read_text(encoding="utf-8-sig")).items():
        artist, sep, song = key.partition("::")
        if not sep or not artist or not song or not isinstance(record, dict):
            raise ValueError(f"Invalid selection rule {key}")
        for field in (
            "album",
            "language",
            "youtube_id",
            "channel_id",
            "artist_id",
            "recording_id",
            "reference_audio",
        ):
            if field in record and not isinstance(record[field], str):
                raise ValueError(f"Invalid {field} in {key}")
        if "youtube_id" in record and not re.fullmatch(r"[A-Za-z0-9_-]{11}", record["youtube_id"]):
            raise ValueError(f"Invalid YouTube ID in {key}")
        for field in ("reject", "accept"):
            values = record.get(field, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError(f"Invalid {field} in {key}")
        channels = record.get("feedback_channels", {})
        if not isinstance(channels, dict) or any(
            not isinstance(channel, str) for channel in channels.values()
        ):
            raise ValueError(f"Invalid channel feedback in {key}")
        if set(record.get("accept", [])) & set(record.get("reject", [])):
            raise ValueError(f"Contradictory feedback for {key}")
        if not isinstance(record.get("history", []), list) or any(
            not isinstance(event, dict)
            or not isinstance(event.get("media"), str)
            or type(event.get("accepted")) is not bool
            for event in record.get("history", [])
        ):
            raise ValueError(f"Invalid review history for {key}")
        normalized = rule_key(artist, song)
        if normalized in rules:
            raise ValueError(f"Duplicate normalized selection rule {key}")
        rules[normalized] = record
    return rules


def credit_match(artist, name):
    target = norm(strip_featuring(artist))
    actual = norm(strip_featuring(name))
    if not target or not actual:
        return False
    return target == actual or (
        min(len(target), len(actual)) >= 6 and fuzz.ratio(target, actual) >= 90
    )


@lru_cache(maxsize=4096)
def title_parts(artist, title):
    main, _ = title_fields(artist, title)
    alias = ""
    parts = re.fullmatch(r"(.+?)\s*[(]([^()]+)[)]\s*", main)
    if parts:
        main, alias = parts.groups()
    main = re.sub(r"\.(?:wmv|mp[34]|avi|flac|wav|m4a)$", "", main.strip(), flags=re.I)
    clean = norm(strip_featuring(main))
    clean = " ".join(remove_matching_noise(_DECORATION.sub(" ", clean)).split())
    clean = re.sub(r" music video$", "", clean)
    who = norm(strip_featuring(artist))
    if who and who in clean:
        clean = re.sub(r"^(?:\d{1,2} (?:19\d\d |20\d\d )?)?(?=" + re.escape(who) + r" )", "", clean)
    if who and clean != who:
        clean = clean.strip().removeprefix(who + " ").removesuffix(" " + who)
        clean = re.sub(r"^\d{1,2} (?:19\d\d |20\d\d )?", "", clean)
    # Some feeds append the artist and format after the version in brackets.
    if not alias and re.search(r"\((?:live|en vivo)\)", main, re.I):
        match = re.fullmatch(r"(.+) (live|en vivo)", clean)
        if match:
            clean, alias = match.groups()
    return " ".join(clean.split()), alias.strip()


def compatible_title(song, title):
    wanted, actual = norm(strip_featuring(song)), norm(strip_featuring(title))
    if (
        not wanted
        or not actual
        or set(VERSION_WORDS.findall(actual)) - set(VERSION_WORDS.findall(wanted))
    ):
        return False
    return wanted == actual or (
        fuzz.ratio(wanted, actual) >= 86
        and not (
            set(wanted.split()) < set(actual.split()) or set(actual.split()) < set(wanted.split())
        )
    )


def title_weights(rows, artist, repertoire=()):
    if repertoire:
        return repertoire_weights(artist, tuple(repertoire))
    titles = [
        r.get("title") or ""
        for r in rows
        if not r.get("artists") or any(credit_match(artist, a) for a in r["artists"])
    ]
    return repertoire_weights(artist, tuple(titles))


@lru_cache(maxsize=128)
def repertoire_weights(artist, titles):
    docs = [set(t.split()) for t in {title_parts(artist, title)[0] for title in titles} if t]
    freq = Counter(word for words in docs for word in words)
    return {word: 1 + math.log((len(docs) + 1) / (n + 1)) for word, n in freq.items()}


def _guest_field(text):
    match = re.search(r"(?:^|\s|[(\[])\s*(?:feat(?:uring)?\.?|ft\.?)\s+([^)\]]+)", text, re.I)
    return _SEPARATOR.split(match[1], maxsplit=1)[0] if match else ""


def guest(text):
    return norm(_guest_field(text))


def role_conflict(row, artist, song, rule):
    names = row.get("artists") or []
    ids = row.get("artist_ids") or []
    requested = guest(song) or guest(artist)
    actual = guest(row.get("title") or "")
    target = norm(strip_featuring(artist))
    if actual and (
        target == actual
        or target in [norm(n) for n in re.split(r",|&", _guest_field(row.get("title") or ""))]
    ):
        return "guest_only"
    if requested and actual and requested != actual:
        return "different_guest"
    if requested and not actual and not any(credit_match(requested, n) for n in names):
        return "unconfirmed_guest"
    if rule.get("artist_id") and not ids and not row.get("_validated_channel"):
        return "unconfirmed_artist_id"
    if rule.get("artist_id") and ids and rule["artist_id"] not in ids:
        return "different_artist_id"
    roles = row.get("artist_roles") or []
    positions = [i for i, n in enumerate(names) if credit_match(artist, n)]
    if rule.get("artist_id") and len(ids) == len(names) and ids:
        positions = [i for i in positions if ids[i] == rule["artist_id"]]
        if not positions:
            return "different_artist_id"
    role = norm(roles[positions[0]]) if positions and len(roles) == len(names) else ""
    if role in {"composer", "songwriter", "publisher", "guest", "featured", "producer"}:
        return "not_lead"
    row["_role_risk"] = bool(
        positions and 0 not in positions and role not in {"lead", "co lead", "primary", "main"}
    )
    row["_artist_credit"] = bool(positions and not row["_role_risk"])
    return ""


def evidence(row, artist, song, weights, rule):
    title = row.get("title") or ""
    main, alias = title_parts(artist, title)
    target = norm(strip_featuring(song))
    if (
        target
        and norm(title).removeprefix(norm(artist) + " ").removesuffix(" " + norm(artist)) == target
    ):
        main, alias = target, ""
    if norm(strip_featuring(title)) == target:
        main, alias = target, ""
    if (
        version := re.match(r"(?:en vivo|live)\b", norm(alias))
    ) and target == f"{main} {version[0]}":
        main = target
    channel = norm(row.get("channel") or row.get("uploader") or "")
    who = norm(strip_featuring(artist))
    credit = row.get("artists") or []
    explicit = any(credit_match(artist, name) for name in credit)
    publisher = (
        channel.removesuffix(" topic")
        .removesuffix("vevo")
        .removesuffix(" oficial")
        .removesuffix(" official")
        .strip()
    )
    credit_fields = _HASHTAGS.sub("", title)
    if title_fields(artist, title)[1]:
        credit_fields = " ".join(_SEPARATOR.split(credit_fields)[:-1])
    named = bool(who and f" {who} " in f" {norm(credit_fields)} ")
    trusted = bool(rule.get("channel_id") and row.get("channel_id") == rule["channel_id"])
    row["_validated_channel"] = trusted
    row["_main_title"], row["_alias"] = main, alias
    key = f"{platform(row)}:{media_id(row)}"
    row["_confirmed"] = key in rule.get("accept", [])
    if key in rule.get("reject", []):
        row["_confirmed"] = False
        return "user_rejected"
    if rule.get("_playlist_recording") and (reason := playlist_release_conflict(row, rule)):
        row["_confirmed"] = False
        return reason
    if rule.get("youtube_id"):
        if platform(row) != "youtube" or media_id(row) != rule["youtube_id"]:
            row["_confirmed"] = False
            return "wrong_id"
        row["_confirmed"] = True
    if row["_confirmed"]:
        return ""
    if reason := role_conflict(row, artist, song, rule):
        return reason
    if rule.get("recording_id") and row.get("recording_id") != rule["recording_id"]:
        if row.get("recording_id"):
            return "different_recording"
        row["_required_recording"] = rule["recording_id"]
    if rule.get("album") and norm(row.get("album") or "") != norm(rule["album"]):
        return "unconfirmed_album"
    language = rule.get("language")
    row["_language_required"] = language if language and not row.get("language") else None
    if language and row.get("language") and row["language"].split("-")[0] != language.split("-")[0]:
        return "language_conflict"
    album = norm(row.get("album") or "")
    if re.search(
        r"\b(?:instrumentales?|pistas?|karaoke|playbacks?|backing tracks?)\b", album
    ) and not re.search(
        r"\b(?:instrumentales?|pistas?|karaoke|playbacks?|backing tracks?)\b",
        target + " " + norm(rule.get("album") or ""),
    ):
        return "backing_album"
    if not target or not main:
        return "missing_title"
    if combined_track(title, song, artist):
        return "unrequested_medley"
    if VERSION_WORDS.search(target) and not set(VERSION_WORDS.findall(target)) <= set(
        VERSION_WORDS.findall(norm(title))
    ):
        return "requested_version_absent"
    if norm(alias) == target and main != target:
        return "alias_only"
    if credit and not explicit:
        return "different_credit"
    if not (explicit or trusted or credit_match(who, publisher) or named):
        return "unconfirmed_artist"
    return title_conflict(row, target, weights, rule)


def title_conflict(row, target, weights, rule):
    """Compare parsed titles independently of incomplete historical credits."""
    main, alias = row["_main_title"], row["_alias"]
    album = norm(row.get("album") or "")
    wanted, actual = set(target.split()), set(main.split())

    def weight(tokens):
        return sum(weights.get(t, 2.0) for t in tokens)

    similarity = fuzz.ratio(target, main) / 100
    coverage = weight(wanted & actual) / max(1, weight(wanted | actual))
    row["_title_similarity"] = round(0.65 * similarity + 0.35 * coverage, 5)
    row["_edition_risk"] = bool(
        (
            alias
            and norm(alias) != target
            and not VERSION_WORDS.search(norm(alias))
            and remove_matching_noise(_DECORATION.sub("", norm(alias))).strip()
        )
    )
    if re.search(
        r"\b(?:japones|portugues|ingles|japanese|portuguese|english|en otro idioma)\b", album
    ):
        row["_language_hint"] = True
        if not (rule.get("album") or rule.get("language") or album in target):
            row["_edition_risk"] = True
    if similarity < 0.84 and coverage < 0.74:
        return "weak_title"
    if wanted != actual and (wanted < actual or actual < wanted) and not VERSION_WORDS.search(main):
        return "partial_title"
    return ""
