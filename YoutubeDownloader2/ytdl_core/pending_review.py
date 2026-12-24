"""The audit's reserve list and the user's decisions about its original rows."""

from __future__ import annotations

import csv
import sqlite3
from dataclasses import dataclass
from pathlib import Path

RESOLUTIONS = {
    "pending": "Sin revisar",
    "identified": "Identificada",
    "linked": "Ya en la lista",
    "dismissed": "Descartada",
    "deferred": "Aplazada",
}


@dataclass(frozen=True)
class AuditRequest:
    number: int
    artist: str
    song: str
    reason: str
    detail: str
    credits: str
    references: tuple[str, ...]


@dataclass(frozen=True)
class Resolution:
    status: str = "pending"
    note: str = ""
    artist: str = ""
    song: str = ""

    def identified_track(self, entry: AuditRequest) -> tuple[str, str]:
        return self.artist or entry.artist, self.song or entry.song


def load_pending_audit() -> dict[int, AuditRequest]:
    package = Path(__file__).resolve().parent
    source = package / "data" / "pending-revision200.csv"
    if not source.is_file():
        source = package.parent / "auditoria_song" / "revision200" / "pendientes.csv"
    requests: dict[int, AuditRequest] = {}
    with source.open(encoding="utf-8-sig", newline="") as stream:
        rows = csv.DictReader(stream, delimiter=";")
        for row in rows:
            number = int(row["Nº original"])
            if number in requests:
                raise ValueError(f"La fila original {number} está repetida en la auditoría.")
            requests[number] = AuditRequest(
                number=number,
                artist=row["Artista solicitado"],
                song=row["Canción solicitada"],
                reason=row["Criterio"],
                detail=row["Detalle"],
                credits=row["Otros créditos del mismo título sin equivalencia confirmada"],
                references=tuple(
                    row[key]
                    for key in (
                        "Referencia o alternativa",
                        "Otra fuente",
                        "Enlace del primer homónimo",
                    )
                    if row[key]
                ),
            )
    return requests


class PendingReviewStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS pending_audit_reviews (
                original_row INTEGER PRIMARY KEY, status TEXT NOT NULL, note TEXT NOT NULL
            )""")
            db.execute("""CREATE TABLE IF NOT EXISTS pending_audit_identifications (
                original_row INTEGER PRIMARY KEY, artist TEXT NOT NULL, song TEXT NOT NULL
            )""")

    def load(self) -> dict[int, Resolution]:
        rows = self.db.execute("""SELECT review.original_row, review.status, review.note,
                   track.artist, track.song FROM pending_audit_reviews AS review
            LEFT JOIN pending_audit_identifications AS track USING (original_row)""")
        return {
            number: Resolution(status, note, artist or "", song or "")
            for number, status, note, artist, song in rows
        }

    def save(self, number: int, resolution: Resolution) -> None:
        with self.db:
            if resolution.status == "pending" and not resolution.note:
                self.db.execute("DELETE FROM pending_audit_reviews WHERE original_row=?", (number,))
            else:
                self.db.execute(
                    """INSERT INTO pending_audit_reviews VALUES (?, ?, ?)
                    ON CONFLICT(original_row) DO UPDATE SET status=excluded.status, note=excluded.note""",
                    (number, resolution.status, resolution.note),
                )
            if resolution.status == "identified":
                self.db.execute(
                    """INSERT INTO pending_audit_identifications VALUES (?, ?, ?)
                    ON CONFLICT(original_row) DO UPDATE SET artist=excluded.artist, song=excluded.song""",
                    (number, resolution.artist, resolution.song),
                )
            else:
                self.db.execute(
                    "DELETE FROM pending_audit_identifications WHERE original_row=?", (number,)
                )
