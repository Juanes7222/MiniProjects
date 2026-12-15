"""Read the same song list and recovery data in the launcher and command line."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path


def songs_from_json(file: Path | None, data: str | None = None) -> dict[str, list[str]]:
    raw = json.loads(file.read_text(encoding="utf-8-sig") if file else (data or ""))
    if not isinstance(raw, dict):
        raise ValueError("Se espera un objeto JSON con una lista de títulos por artista.")
    songs: dict[str, list[str]] = {}
    for artist, titles in raw.items():
        # --update-json writes an object keyed by song, with a status for each one.
        if isinstance(titles, dict) and all(
            isinstance(info, dict) and "status" in info for info in titles.values()
        ):
            titles = list(titles)
        if (
            not artist.strip()
            or not isinstance(titles, list)
            or not all(isinstance(title, str) and title.strip() for title in titles)
        ):
            raise ValueError(f"Se espera una lista de títulos no vacíos para {artist!r}.")
        songs[artist] = list(dict.fromkeys(titles))
    return songs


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
