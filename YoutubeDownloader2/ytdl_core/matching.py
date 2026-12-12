"""Evidence shared by search, scoring, decision and verification."""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from rapidfuzz import fuzz

from .utils import normalize_title as norm, strip_featuring, remove_matching_noise

YOUTUBE = {"youtube", "ytmusic_api", "ytmusic_album", "channel"}
VERSION_WORDS = re.compile(
    r"\b(?:en vivo|live|acoustic|acustic[oa]|karaoke|instrumental|remix|medley|pista|cover|popurri|playback|radio edit)\b"
)
_DECORATION = re.compile(
    r"\b(?:(?:version )?remasterizad[oa](?: \d{4})?|video oficial|audio oficial|official lyric video|video con letra|video lyric|lyric video|lyrics?|con letra|remaster(?:izad[oa])?(?: \d{4})?)\b"
)


def platform(row):
    source = row.get("_source") or row.get("source") or "youtube"
    return "youtube" if source in YOUTUBE else source


def media_id(row):
    if row.get("id"):
        return str(row["id"])
    url = urlparse(row.get("webpage_url") or row.get("url") or "")
    if platform(row) == "youtube":
        return (parse_qs(url.query).get("v") or [url.path.rstrip("/").split("/")[-1]])[0]
    return url.geturl()


def rule_key(artist, song):
    return f"{norm(artist)}::{norm(song)}"


def load_rules(path: Path) -> dict:
    rules = {}
    for key, record in json.loads(path.read_text(encoding="utf-8-sig")).items():
        artist, sep, song = key.partition("::")
        if not sep or not artist or not song or not isinstance(record, dict):
            raise ValueError(f"Invalid selection rule {key}")
        for field in ("album", "language", "youtube_id", "channel_id"):
            if field in record and not isinstance(record[field], str):
                raise ValueError(f"Invalid {field} in {key}")
        if "youtube_id" in record and not re.fullmatch(r"[A-Za-z0-9_-]{11}", record["youtube_id"]):
            raise ValueError(f"Invalid YouTube ID in {key}")
        for field in ("reject", "accept"):
            values = record.get(field, [])
            if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
                raise ValueError(f"Invalid {field} in {key}")
        if set(record.get("accept", [])) & set(record.get("reject", [])):
            raise ValueError(f"Contradictory feedback for {key}")
        rules[rule_key(artist, song)] = record
    return rules


def credit_match(artist, name):
    target = norm(strip_featuring(artist))
    actual = norm(strip_featuring(name))
    if not target or not actual:
        return False
    return target == actual or (
        min(len(target), len(actual)) >= 6 and fuzz.ratio(target, actual) >= 90
    )


def title_parts(artist, title):
    main, alias = title, ""
    parts = re.fullmatch(r"(.+?)\s*[(]([^()]+)[)]\s*", title)
    if parts:
        main, alias = parts.groups()
    main = re.sub(r"\.(?:wmv|mp[34]|avi|flac|wav|m4a)$", "", main.strip(), flags=re.I)
    clean = norm(strip_featuring(main))
    clean = remove_matching_noise(_DECORATION.sub(" ", clean))
    who = norm(strip_featuring(artist))
    if who and who in clean:
        clean = re.sub(r"^(?:\d{1,2} (?:19\d\d |20\d\d )?)?(?=" + re.escape(who) + r" )", "", clean)
    if who and clean != who:
        clean = clean.strip().removeprefix(who + " ").removesuffix(" " + who)
        clean = re.sub(r"^\d{1,2} (?:19\d\d |20\d\d )?", "", clean)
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


def title_weights(rows, artist):
    docs = [set(title_parts(artist, r.get("title") or "")[0].split()) for r in rows]
    freq = Counter(word for words in docs for word in words)
    return {word: 1 + math.log((len(docs) + 1) / (n + 1)) for word, n in freq.items()}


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
    named = bool(who and f" {who} " in f" {norm(title)} ")
    trusted = bool(rule.get("channel_id") and row.get("channel_id") == rule["channel_id"])
    row["_validated_channel"] = trusted
    row["_main_title"], row["_alias"] = main, alias
    key = f"{platform(row)}:{media_id(row)}"
    row["_confirmed"] = key in rule.get("accept", [])
    if key in rule.get("reject", []):
        row["_confirmed"] = False
        return "user_rejected"
    if rule.get("youtube_id"):
        if platform(row) != "youtube" or media_id(row) != rule["youtube_id"]:
            row["_confirmed"] = False
            return "wrong_id"
        row["_confirmed"] = True
    if row["_confirmed"]:
        return ""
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
    wanted, actual = set(target.split()), set(main.split())

    def weight(tokens):
        return sum(weights.get(t, 2.0) for t in tokens)

    similarity = fuzz.ratio(target, main) / 100
    coverage = weight(wanted & actual) / max(1, weight(wanted | actual))
    row["_title_similarity"] = round(0.65 * similarity + 0.35 * coverage, 5)
    row["_artist_credit"] = explicit
    row["_edition_risk"] = bool(
        (
            alias
            and norm(alias) != target
            and not VERSION_WORDS.search(norm(alias))
            and remove_matching_noise(_DECORATION.sub("", norm(alias))).strip()
        )
    )
    if similarity < 0.84 and coverage < 0.74:
        return "weak_title"
    if wanted != actual and (wanted < actual or actual < wanted) and not VERSION_WORDS.search(main):
        return "partial_title"
    return ""
