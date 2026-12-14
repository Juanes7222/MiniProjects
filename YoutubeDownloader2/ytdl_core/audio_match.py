"""Conservative alignment of local Chromaprint streams, with no network lookup."""

from __future__ import annotations

import json
import subprocess
from functools import lru_cache
from pathlib import Path

from .fingerprint import find_fpcalc

# Chromaprint's default analysis advances a third of a 4096-sample window.
STEP = 1365 / 11025
MIN_FRAMES = 200
MAX_SHIFT = round(45 / STEP)


def _distance(a, b):
    # Compare unsigned 32-bit subfingerprints, even across signed fpcalc builds.
    return sum(((x ^ y) & 0xFFFFFFFF).bit_count() for x, y in zip(a, b)) / (32 * len(a))


def align(first, second):
    """Use a shared offset for the entire excerpt. A shared intro alone is insufficient."""
    empty = dict(verdict="insufficient", fingerprint_distance=None, windows=[], coverage=0.0)
    shorter = min(len(first), len(second))
    if shorter < MIN_FRAMES or min(len(set(first)), len(set(second))) < 32:
        return empty
    required = max(MIN_FRAMES, (shorter * 2 + 2) // 3)
    # Screen the whole offset range on sparse frames, then refine the best offsets.
    offsets = []
    for shift in range(
        -min(MAX_SHIFT, len(second) - required), min(MAX_SHIFT, len(first) - required) + 1
    ):
        i, j = max(shift, 0), max(-shift, 0)
        size = min(len(first) - i, len(second) - j)
        error = _distance(first[i : i + size : 7], second[j : j + size : 7])
        offsets.append((error, abs(shift), shift))
    best = None
    for _, _, shift in sorted(offsets)[:8]:
        i, j = max(shift, 0), max(-shift, 0)
        size = min(len(first) - i, len(second) - j)
        a, b = first[i : i + size], second[j : j + size]
        score = (_distance(a, b), -size, abs(shift), shift)
        if best is None or score < best:
            best = score
    if best is None:
        return empty
    distance, minus_size, _, shift = best
    size = -minus_size
    i, j = max(shift, 0), max(-shift, 0)
    count = max(3, min(12, size // 72))
    windows = []
    for k in range(count):
        start, end = k * size // count, (k + 1) * size // count
        a, b = first[i + start : i + end], second[j + start : j + end]
        if min(len(set(a)), len(set(b))) < 12:
            windows.append(None)
        else:
            windows.append(round(_distance(a, b), 5))
    valid = [x for x in windows if x is not None]
    matching = sum(x <= 0.15 for x in valid)
    verdict = "insufficient"
    if len(valid) >= 3 and len(valid) * 4 >= count * 3:
        if distance <= 0.15 and matching * 4 >= len(valid) * 3 and max(valid) <= 0.24:
            verdict = "match"
        elif distance >= 0.25 and matching * 2 < len(valid):
            verdict = "different"
        else:
            verdict = "uncertain"
    return dict(
        verdict=verdict,
        fingerprint_distance=round(distance, 5),
        offset_seconds=round(shift * STEP, 2),
        overlap_seconds=round(size * STEP, 2),
        coverage=round(size / shorter, 4),
        windows=windows,
        matching=matching,
    )


@lru_cache(maxsize=24)
def _frames(command, path, size, mtime, ctime):
    result = subprocess.run(
        [command, "-raw", "-json", "-length", "180", str(path)], timeout=45, capture_output=True
    )
    # fpcalc can emit a complete fingerprint with a decoding EOF warning.
    if result.returncode and not (result.returncode == 3 and b"End of file" in result.stderr):
        raise ValueError("No se pudo leer el audio con fpcalc")
    data = json.loads(result.stdout)
    frames = data.get("fingerprint") if isinstance(data, dict) else None
    if not isinstance(frames, list) or not all(type(x) is int for x in frames):
        raise ValueError("Huella de audio no válida")
    return tuple(frames)


def frames(source, *, cache=True):
    command = find_fpcalc()
    if not command:
        raise ValueError("Falta fpcalc (Chromaprint)")
    path = Path(source).resolve(strict=True)
    if not path.is_file():
        raise ValueError("Se requiere un archivo de audio local")
    st = path.stat()
    reader = _frames if cache else _frames.__wrapped__
    return reader(command, path, st.st_size, st.st_mtime_ns, st.st_ctime_ns)


def compare_files(path, reference, *, cache=True):
    return align(frames(path, cache=cache), frames(reference, cache=cache))


def describe(evidence):
    verdict = {
        "match": "Coincidencia acústica",
        "different": "Audio diferente",
        "uncertain": "Coincidencia parcial",
        "insufficient": "Evidencia insuficiente",
    }.get(evidence.get("verdict"))
    if not verdict:
        return ""
    if evidence.get("fingerprint_distance") is None:
        return verdict
    offset = (
        f"desfase {evidence['offset_seconds']:+.2f} s · " if evidence["verdict"] == "match" else ""
    )
    return (
        f"{verdict} · {evidence['matching']}/{len(evidence['windows'])} tramos · "
        f"error de bits {evidence['fingerprint_distance']:.1%} · "
        f"{offset}{evidence['overlap_seconds']:.1f} s comparados"
    )
