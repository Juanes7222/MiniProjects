"""Produce a separate, loadable song list from the audit's confirmed additions."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..json_io import write_json_atomic
from ..matching import norm, rule_key
from ..pending_review import AuditRequest, Resolution
from .inputs import parse_song_list


@dataclass(frozen=True)
class ProposalDuplicate:
    artist: str
    title: str
    in_base: bool


@dataclass(frozen=True)
class SongProposal:
    source: Path
    base_contents: bytes
    document: dict[str, Any]
    additions: tuple[tuple[str, str], ...]
    duplicates: tuple[ProposalDuplicate, ...]


def prepare_song_proposal(
    source: Path,
    entries: dict[int, AuditRequest],
    resolutions: dict[int, Resolution],
) -> SongProposal:
    tracks = [
        resolutions[number].identified_track(entry)
        for number, entry in entries.items()
        if number in resolutions and resolutions[number].status == "identified"
    ]
    if not tracks:
        raise ValueError("Marca al menos una canción como Identificada para exportar.")
    if not source.is_file():
        raise ValueError(f"No se encontró la lista base en {source.resolve()}.")

    base_contents = source.read_bytes()
    document = json.loads(base_contents.decode("utf-8-sig"))
    songs, _ = parse_song_list(document)
    base_keys = {rule_key(artist, title) for artist, titles in songs.items() for title in titles}
    seen = base_keys.copy()
    artists: dict[str, str] = {}
    for artist in songs:
        artists.setdefault(norm(artist), artist)

    additions = []
    duplicates = []
    for artist, title in tracks:
        key = rule_key(artist, title)
        if key in seen:
            duplicates.append(ProposalDuplicate(artist, title, in_base=key in base_keys))
            continue
        group = artist if artist in document else artists.setdefault(norm(artist), artist)
        titles = document.setdefault(group, [])
        if isinstance(titles, dict):
            titles[title] = {"status": "pending"}
        else:
            titles.append(title)
        seen.add(key)
        additions.append((group, title))
    return SongProposal(source, base_contents, document, tuple(additions), tuple(duplicates))


def export_song_proposal(proposal: SongProposal, output: Path) -> Path:
    if not proposal.additions:
        raise ValueError("No hay canciones nuevas para exportar.")
    if proposal.source.read_bytes() != proposal.base_contents:
        raise ValueError("La lista base cambió. Vuelve a abrir la vista previa.")

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S_%f")
    destination = output / f"{proposal.source.stem}.propuesta-{timestamp}.json"
    write_json_atomic(destination, proposal.document)
    return destination
