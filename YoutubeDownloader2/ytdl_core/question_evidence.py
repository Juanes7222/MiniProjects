"""Extract short, attribute-specific evidence for the recording questions."""

from __future__ import annotations

import re

from .matching import norm

# Match labels, not arbitrary occurrences of an artist name or a language in lyrics.
_CREDIT = re.compile(
    r"\b(?:voz principal|vocalista|interprete|interpretad[oa] por|lead vocals?|performed by|"
    r"cantante|dueto|feat|featuring|invitad[oa]|guest|autor|escrit[oa] por|composicion|"
    r"compositor|songwriter|written by|composed by)\b"
)
_LANGUAGE = re.compile(
    r"\b(?:cantad[ao] en|idioma|adaptacion|traduccion|bilingue|sung in|translation|"
    r"bilingual|translated|language|version en|english|japanese|portuguese|portugues|japones)\b"
)
_VOCAL = re.compile(
    r"\b(?:pista instrumental|sin voz|sin voces|sin vocal|karaoke|backing track|"
    r"instrumental version|version instrumental|no lead vocals|cover|medley|popurri|playback)\b"
)
_MASTER = re.compile(
    r"\b(?:remaster\w*|remix|remezcla|reissue|reedicion|nueva grabacion|"
    r"regrab\w*|re recording|rerecorded|new recording|original master)\b"
)
_MIX = re.compile(r"\b(?:remix|remezcla)\b")
_ADAPTATION = re.compile(
    r"\b(?:adaptacion|traducid[ao]|traduccion|translation|translated)\b.*"
    r"\b(?:cantad[ao]|sung|idioma|ingles|espanol|portugues|english|spanish|portuguese)\b"
)
_LENGTH = re.compile(
    r"\b(?:extracto|fragmento|adelanto|recorte|abreviad[ao]|preview|teaser|shortened|"
    r"radio edit|excerpt|snippet|full length|complete recording|grabacion completa)\b"
)
_LEAD = re.compile(
    r"(?:^|[.\n;|])\s*(?:voz principal|lead vocals?|performed by|int[eé]rprete|"
    r"interpretad[ao] por)\s*[:\-]\s*([^.\n;|]{2,100})",
    re.I,
)


def _snippets(lines, pattern):
    """Prefer relevant clauses even after long boilerplate. Bound the context per question."""
    parts = []
    for original, text in lines:
        match = pattern.search(text)
        if match:
            start = max(0, match.start() - 55)
            parts.append(original[start : start + 155])
            if len(parts) == 3:
                break
    return " · ".join(parts)[:360]


def inspect_metadata(row, artist, song, reference):
    description = (row.get("description") or "")[:8192]
    lines = [
        (s.strip(), norm(s.strip()))
        for s in re.split(r"[\r\n;|]+|(?<=\.)\s+", description)
        if s.strip()
    ]
    notes = {
        name: _snippets(lines, pattern)
        for name, pattern in (
            ("artist", _CREDIT),
            ("language", _LANGUAGE),
            ("version", _VOCAL),
            ("release", _MASTER),
            ("length", _LENGTH),
        )
    }
    release = norm(f"{row.get('album') or ''} {row['title']}")
    requested = norm(song)
    duration = int(row.get("duration") or 0)
    ref = int(row.get("_reference_duration") or reference.get("duration_seconds") or 0)
    # An unrelated upload's length is never a reference.
    shorter = bool(ref > 0 and duration > 0 and ref - duration > 25 and duration < 0.85 * ref)
    issues = []
    lead = _LEAD.search(description)
    if lead and norm(artist) and f" {norm(artist)} " not in f" {norm(lead[1])} ":
        issues.append("conflicting_lead")
    if shorter and not re.search(
        r"\b(?:edit|fragmento|extracto|excerpt|recorte|preview)\b", requested
    ):
        issues.append("shorter_than_reference")
    return {
        "notes": notes,
        "duration": ref or None,
        "shorter": shorter,
        "mix_hint": bool(_MIX.search(norm(notes["release"])) and not _MIX.search(requested)),
        "translation_hint": bool(
            _ADAPTATION.search(norm(notes["language"])) and not reference.get("language")
        ),
        "release": bool(
            notes["release"] or _MASTER.search(release) or row.get("_release_conflict")
        ),
        "length": bool(notes["length"] or _LENGTH.search(release) or shorter),
        "issues": issues,
    }


def needs_model_review(row, artist, song, reference):
    """A transport failure leaves these signals unresolved, even at high heuristic scores."""
    hints = inspect_metadata(row, artist, song, reference or {})
    return bool(hints["issues"] or any(hints["notes"].values()))
