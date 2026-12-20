"""Compare releases independently of the order returned by a search provider."""

from __future__ import annotations

import re

from .matching import media_id, norm, platform


# Match release labels rather than words in the work's title or in its lyrics.
_TAGS = {
    "backing": r"karaoke|instrumentales?|pistas? instrumentales?|backing track|sin voz principal",
    "cover": r"cover|tributo a|homenaje a",
    "medley": r"medley|popurri|potpourri",
    "remix": r"remix|remezcla|re mixed",
    "rerecorded": r"regrabacion|regrabad[ao]|nueva grabacion|re recorded|rerecorded|re recording",
    "excerpt": r"radio edit|extracto|fragmento|short version|version corta|preview",
    "remaster": r"remaster\w*",
    "acoustic": r"acoustic|acustic[oa]|unplugged",
    "live": r"en vivo|live|en directo",
}
_PATTERNS = {name: re.compile(r"\b(?:" + pattern + r")\b") for name, pattern in _TAGS.items()}


def edition_tags(title, album=""):
    text = norm(f"{title or ''} {album or ''}")
    return [name for name, pattern in _PATTERNS.items() if pattern.search(text)]


def edition_conflict(row, song, rule):
    """Separate version metadata from a requested song that happens to contain a marker."""
    title = row.get("title") or ""
    suffix = " ".join(re.split(r"[\[(]|\s+[-–—|]\s+", title)[1:])
    album = row.get("album") or ""
    tags = edition_tags(suffix, album)
    row["_edition_tags"] = tags
    wanted = set(edition_tags(song, f"{rule.get('album', '')} {rule.get('edition', '')}"))
    if row.get("_confirmed"):
        return None
    # An album named 'Live' or 'Acústico' can itself be the first recording.
    for tag in tags:
        if tag in wanted or tag in {"live", "acoustic", "remaster"}:
            continue
        if tag == "cover" and not _PATTERNS[tag].search(norm(suffix)):
            continue
        return "unrequested_" + tag
    if row.get("_credit_conflict"):
        return "conflicting_credits"
    reference = row.get("_reference_album")
    recording = row.get("recording_id")
    wanted_id = rule.get("recording_id") or row.get("_reference_recording")
    if recording and wanted_id and recording != wanted_id:
        return "different_recording"
    if reference and album and norm(reference) != norm(album) and not rule.get("album"):
        # A catalogue names a release, not necessarily a unique recording.
        # A reissue may share its master. Require evidence before accepting it.
        if wanted_id and not recording:
            row["_required_recording"] = wanted_id
            row["_edition_risk"] = True
        elif not wanted_id:
            return "album_mismatch"
    return None


def release_key(album):
    return re.sub(
        r"\b(?:en vivo|live|remaster(?:ed|izad[oa])?(?: \d{4})?)\b", "", norm(album or "")
    ).strip()


def same_recording(left, right):
    if left.get("recording_id") and right.get("recording_id"):
        return left["recording_id"] == right["recording_id"]
    return bool(
        media_id(left) and media_id(left) == media_id(right) and platform(left) == platform(right)
    )


def prefer_original(row, other):
    """Prefer the unmarked release over its unrequested remaster, never bypass a veto."""
    album = release_key(row.get("album"))
    return bool(
        album
        and album == release_key(other.get("album"))
        and row.get("artist_ids")
        and row["artist_ids"] == other.get("artist_ids")
        and row.get("_main_title") == other.get("_main_title")
        and row.get("duration")
        and other.get("duration")
        and abs(int(row["duration"]) - int(other["duration"])) <= 4
        and not (
            row.get("recording_id")
            and other.get("recording_id")
            and row["recording_id"] != other["recording_id"]
        )
        and not row.get("_edition_risk")
        and "alternate_master"
        not in (row.get("_heuristic_breakdown") or row.get("_score_breakdown", {}))
        and "alternate_master"
        in (other.get("_heuristic_breakdown") or other.get("_score_breakdown", {}))
    )


def assess_editions(scored, threshold, margin):
    """Flag conflicting peers. Do not compare a catalogue hit against every low-ranked repost."""
    eligible = [r for r, score, _ in scored if score >= threshold and not r.get("_confirmed")]
    for i, row in enumerate(eligible):
        for peer in eligible[i + 1 :]:
            if row["_composite_score"] - peer["_composite_score"] > margin:
                break
            if row["_main_title"] != peer["_main_title"] or same_recording(row, peer):
                continue
            a, b = (norm(r.get("album") or "") for r in (row, peer))
            if prefer_original(row, peer) or prefer_original(peer, row):
                continue
            diff = abs(int(row["duration"]) - int(peer["duration"]))
            performances = {"acoustic", "live"}
            different_performance = bool(
                (set(row.get("_edition_tags", ())) ^ set(peer.get("_edition_tags", ())))
                & performances
            )
            if not (
                diff > 25
                or different_performance
                or (a and b and a != b)
                or (row.get("recording_id") and peer.get("recording_id"))
            ):
                continue
            for item in (row, peer):
                item.setdefault("_risk_before_release", bool(item.get("_edition_risk")))
                item["_release_conflict"] = True
                item["_edition_risk"] = True
                item["_fp_risk"] = True
                item["_conflict_with"] = media_id(peer if item is row else row)


def unresolved(row):
    return bool(
        row.get("_edition_risk")
        or row.get("_role_risk")
        or row.get("_language_required")
        or row.get("_required_recording")
    )
