"""Choose the work for a new list without changing the library or its retry queue."""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from ..retry_queue import load_retry_details
from ..state import PRESENT_STATUSES, load_state
from .tui_events import Pair, failure_code

POLICIES = {
    "retry": "Reintentar",
    "skip": "Omitir",
    "only": "Solo fallidas de esta lista",
    "reasons": "Reintentar según motivo",
}


def previous_failures(output: Path, records: dict, *, attempts=None) -> dict[Pair, str]:
    """The retry queue also records failures that occurred before state was saved."""
    failures = {
        pair: row.get("failure_code") or failure_code(row) or "other"
        for pair, row in records.items()
        if row.get("status") == "failed"
    }
    for item in load_retry_details(output):
        pair = item["artist"], item["song"]
        if records.get(pair, {}).get("status") in PRESENT_STATUSES:
            continue
        if attempts is not None:
            attempts[pair] = [item.get("attempts"), item.get("last_attempt")]
        if failures.get(pair, "other") == "other":
            failures[pair] = failure_code(dict(item, status="failed")) or "other"
    return failures


@dataclass
class DownloadPlan:
    pairs: list[Pair]
    failures: dict[Pair, str]

    @classmethod
    def preview(cls, songs, output, config):
        state = load_state(output, config.STATE_FILE)
        records = {tuple(k.split("::", 1)): r for k, r in state["downloads"].items() if "::" in k}
        pairs = [(a, t) for a, titles in songs.items() for t in titles]
        return cls(pairs, previous_failures(output, records))

    def counts(self):
        return Counter(self.failures[p] for p in self.pairs if p in self.failures)

    def select(self, policy="retry", reasons=()):
        selected: dict[str, list[str]] = {}
        for pair in self.pairs:
            code = self.failures.get(pair)
            if policy == "only" and code is None:
                continue
            if code and (policy == "skip" or (policy == "reasons" and code not in reasons)):
                continue
            artist, title = pair
            selected.setdefault(artist, []).append(title)
        return selected
