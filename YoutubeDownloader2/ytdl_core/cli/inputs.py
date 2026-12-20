"""Read the same song list and recovery data in the launcher and command line."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from ..matching import rule_key
from ..playlist import recording_fields


def parse_song_list(
    raw: object,
) -> tuple[dict[str, list[str]], dict[tuple[str, str], dict[str, str]]]:
    if not isinstance(raw, dict):
        raise ValueError("Se espera un objeto JSON con una lista de títulos por artista.")
    songs: dict[str, list[str]] = {}
    recordings: dict[tuple[str, str], dict[str, str]] = {}
    seen: dict[str, dict[str, str]] = {}
    for artist, titles in raw.items():
        # Read the annotated format written by --update-json, including legacy files.
        if isinstance(titles, dict) and all(
            isinstance(info, dict) and "status" in info for info in titles.values()
        ):
            titles = [dict(info, title=title) for title, info in titles.items()]
        if not isinstance(artist, str) or not artist.strip() or not isinstance(titles, list):
            raise ValueError(f"Se espera una lista de títulos no vacíos para {artist!r}.")
        song_titles: dict[str, None] = {}
        for entry in titles:
            title = entry.get("title") if isinstance(entry, dict) else entry
            if not isinstance(title, str) or not title.strip():
                raise ValueError(f"Se espera un título no vacío para {artist!r}.")
            try:
                fields = recording_fields(entry) if isinstance(entry, dict) else {}
            except ValueError as exc:
                raise ValueError(f"{artist} · {title} · {exc}") from exc
            key = rule_key(artist, title)
            if key in seen and fields != seen[key]:
                raise ValueError(f"Hay especificaciones distintas para {artist} · {title}.")
            seen[key] = fields
            if fields:
                recordings[artist, title] = fields
            song_titles[title] = None
        songs[artist] = list(song_titles)
    return songs, recordings


def read_song_list(file: Path | None, data: str | None = None):
    return parse_song_list(json.loads(file.read_text(encoding="utf-8-sig") if file else (data or "")))


def songs_from_json(file: Path | None, data: str | None = None) -> dict[str, list[str]]:
    return read_song_list(file, data)[0]


def pending_session(output: Path):
    from .tui_session import History

    if not (output / ".ytdl-history.sqlite3").is_file():
        raise ValueError("No se encontró historial en esta biblioteca.")
    history = History(output)
    try:
        pending = history.unfinished()
        if history.error:
            raise ValueError(history.error)
    except sqlite3.Error as exc:
        raise ValueError(f"No se pudo recuperar el historial · {exc}") from exc
    finally:
        history.close()
    if not pending:
        raise ValueError("No hay sesiones interrumpidas en esta carpeta.")
    return pending
