"""Compare releases independently of the order returned by a search provider."""

from __future__ import annotations

import re

from .matching import norm


def release_key(album):
    return re.sub(
        r"\b(?:en vivo|live|remaster(?:ed|izad[oa])?(?: \d{4})?)\b", "", norm(album or "")
    ).strip()


def same_recording(left, right):
    if left.get("recording_id") and right.get("recording_id"):
        return left["recording_id"] == right["recording_id"]
    return bool(
        left.get("id")
        and left["id"] == right.get("id")
        and left.get("_source") == right.get("_source")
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
        and abs(int(row["duration"]) - int(other["duration"])) <= 4
        and not (
            row.get("recording_id")
            and other.get("recording_id")
            and row["recording_id"] != other["recording_id"]
        )
        and not row.get("_edition_risk")
        and "alternate_master" not in row["_score_breakdown"]
        and "alternate_master" in other["_score_breakdown"]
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
            if not (
                diff > 25
                or (a and b and a != b)
                or (row.get("recording_id") and peer.get("recording_id"))
            ):
                continue
            for item in (row, peer):
                item["_release_conflict"] = True
                item["_edition_risk"] = True
                item["_fp_risk"] = True


def unresolved(row):
    return bool(
        row.get("_edition_risk")
        or row.get("_role_risk")
        or row.get("_language_required")
        or row.get("_required_recording")
    )
