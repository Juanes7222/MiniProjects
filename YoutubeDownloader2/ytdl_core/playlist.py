"""Recording constraints supplied by a song list."""

from __future__ import annotations

import re

from .matching import rule_key

RECORDING_FIELDS = ("album", "edition", "youtube_id")


def recording_fields(entry: object) -> dict[str, str]:
    if not isinstance(entry, dict):
        raise ValueError("Se espera un objeto con los datos de la grabación")
    fields = {}
    for field in RECORDING_FIELDS:
        if field in entry:
            value = entry[field]
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{field} debe ser un texto no vacío")
            fields[field] = value.strip()
    if "youtube_id" in fields and not re.fullmatch(r"[A-Za-z0-9_-]{11}", fields["youtube_id"]):
        raise ValueError("youtube_id debe contener los 11 caracteres del identificador de vídeo")
    return fields


def merge_recordings(rules: dict, recordings: dict[tuple[str, str], dict[str, str]]) -> None:
    for (artist, song), fields in recordings.items():
        key = rule_key(artist, song)
        base = rules.get(key, {})
        # A playlist can request a different release from an earlier approval.
        # Preserve exclusions, review history and other independent criteria.
        release_fields = (*RECORDING_FIELDS, "accept", "recording_id", "reference_audio")
        rule = {k: v for k, v in base.items() if k not in release_fields}
        rules[key] = {**rule, **fields, "_playlist_recording": True}


def saved_recording(rules: dict, artist: str, song: str) -> dict[str, str]:
    rule = rules.get(rule_key(artist, song), {})
    return recording_fields(rule) if rule.get("_playlist_recording") else {}


def playlist_entry(rules: dict, artist: str, song: str) -> str | dict[str, str]:
    fields = saved_recording(rules, artist, song)
    return dict(fields, title=song) if fields else song
