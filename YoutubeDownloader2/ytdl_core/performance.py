"""Stage admission and local measurements. No titles, audio, requests or credentials."""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing, contextmanager, suppress
from datetime import datetime, timezone

from .matching import platform

DB = ".ytdl-performance.sqlite3"


class Admission:
    """Decrease admission under sustained pressure. Never suspend in-progress work."""

    def __init__(self, caps, sample=None, gpu=False):
        self.caps = dict(caps)
        self.limits = dict(caps)
        self.in_use = Counter()
        self.lock = threading.Condition()
        self.sample = sample or self.resources
        self.pressure = ""
        self.peak = {"cpu": 0.0, "ram": 0.0, "vram": 0.0}
        self.previous = None
        self.nv = None
        if gpu:
            with suppress(Exception):
                import pynvml

                pynvml.nvmlInit()
                self.nv = pynvml
        self.next_sample = 0.0
        self.low = self.high = self.changes = 0
        self.minimum = dict(caps)

    def close(self):
        if self.nv:
            with suppress(Exception):
                self.nv.nvmlShutdown()
            self.nv = None

    def resources(self):
        # Workers rotate. A thread-local cpu_percent baseline misses spikes.
        import psutil

        current = psutil.cpu_times()
        sample = (current.user + current.system, current.idle)
        cpu = 0.0
        if self.previous:
            used = max(0, sample[0] - self.previous[0])
            idle = max(0, sample[1] - self.previous[1])
            cpu = 100 * used / max(0.001, used + idle)
        self.previous = sample
        vram = 0.0
        if self.nv:
            with suppress(Exception):
                mem = self.nv.nvmlDeviceGetMemoryInfo(self.nv.nvmlDeviceGetHandleByIndex(0))
                vram = 100 * mem.used / mem.total
        return cpu, psutil.virtual_memory().percent, vram

    def adjust(self, cpu, ram, vram=0):
        for name, value in (("cpu", cpu), ("ram", ram), ("vram", vram)):
            self.peak[name] = round(max(value, self.peak[name]), 1)
        critical = ram >= 94 or vram >= 97
        busy = cpu >= 92 or ram >= 88 or vram >= 92
        self.high = self.high + 1 if busy else 0
        self.low = self.low + 1 if cpu < 75 and ram < 80 and vram < 88 else 0
        for name, cap in self.caps.items():
            old = self.limits[name]
            limit = old
            if critical:
                limit = 1
            elif self.high >= 2:
                limit = max(1, old // 2)
            elif self.low >= 3:
                limit = min(cap, old + 1)
            if limit != old:
                self.changes += 1
                self.minimum[name] = min(limit, self.minimum[name])
                self.limits[name] = limit
        if self.high >= 2 or critical:
            self.pressure = ", ".join(
                f"{label} {reading:.0f}%"
                for label, reading, threshold in (("CPU", cpu, 92), ("RAM", ram, 88), ("VRAM", vram, 92))
                if reading >= threshold
            )
            self.high = 0
        if self.low >= 3:
            self.low = 0

    @contextmanager
    def slot(self, stage, stop):
        with self.lock:
            while not stop.is_set():
                now = time.monotonic()
                if now >= self.next_sample:
                    self.next_sample = now + 1
                    with suppress(ImportError, OSError, RuntimeError):
                        reading = self.sample()
                        if reading is not None:
                            self.adjust(*reading)
                if self.in_use[stage] < self.limits[stage]:
                    break
                self.lock.wait(0.25)
            self.in_use[stage] += 1
        try:
            yield
        finally:
            with self.lock:
                self.in_use[stage] -= 1
                self.lock.notify_all()


def timings(results, field):
    grouped: dict[str, list[float]] = {}
    for row in results:
        for stage, ms in getattr(row, field).items():
            grouped.setdefault(stage, []).append(ms)
    output = {}
    for stage, values in grouped.items():
        values.sort()
        n = len(values)
        output[stage] = dict(
            n=n,
            p50=values[(n - 1) // 2],
            p95=values[math.ceil(n * 0.95) - 1],
            total=round(sum(values), 2),
        )
    return output


def _digest(decision, media):
    return hashlib.sha256(f"{decision}\0{media}".encode()).hexdigest()


def summarize(results, seconds, provider, admission, stats):
    stages = timings(results, "stage_ms")
    queues = timings(results, "queue_ms")
    top = {
        k: v["total"]
        for k, v in stages.items()
        if k in ("search", "verify", "download", "finalize")
    }
    labels = []
    for row in results:
        if row.status == "downloaded" and row.decision_id and row.final_candidate_id:
            media = platform({"source": row.source}) + ":" + row.final_candidate_id
            labels.append(_digest(row.decision_id, media))
    return dict(
        started=datetime.fromtimestamp(time.time() - seconds, timezone.utc).isoformat(
            timespec="seconds"
        ),
        provider=provider,
        seconds=round(seconds, 3),
        count=len(results),
        statuses=dict(Counter(row.status for row in results)),
        reviews=sum(bool(row.decision_needs_review) for row in results),
        fingerprints=sum(bool(row.fingerprint_verified) for row in results),
        references=sum((row.audio_evidence or {}).get("verdict") == "match" for row in results),
        bottleneck=max(top, key=top.get) if top else None,
        stages=stages,
        queues=queues,
        resources=dict(
            changes=admission.changes,
            minimum=admission.minimum,
            caps=admission.caps,
            peak=admission.peak,
        )
        if admission
        else {},
        usage=stats,
        decisions=labels,
    )


def record(folder, data):
    with closing(sqlite3.connect(folder / DB, timeout=2)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS runs(id INTEGER PRIMARY KEY, data TEXT NOT NULL)")
        db.execute("INSERT INTO runs(data) VALUES(?)", (json.dumps(data, allow_nan=False),))
        db.execute("DELETE FROM runs WHERE id <= (SELECT MAX(id)-500 FROM runs)")


def history(folder, rules, limit=20):
    path = folder / DB
    if not path.is_file():
        return []
    votes = {}
    for rule in rules.values():
        for event in rule.get("history", []):
            if (
                event.get("decision_id")
                and event.get("media")
                and type(event.get("accepted")) is bool
            ):
                votes[_digest(event["decision_id"], event["media"])] = event["accepted"]
    rows = []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        for (payload,) in db.execute("SELECT data FROM runs ORDER BY id DESC LIMIT ?", (limit,)):
            row = json.loads(payload)
            labels = [votes[k] for k in set(row.pop("decisions", [])) if k in votes]
            row.update(
                reviewed=len(labels),
                accepted=sum(labels),
                reviewed_precision=round(sum(labels) / len(labels), 5) if labels else None,
            )
            rows.append(row)
    return rows


def print_history(folder, rules, console):
    from rich.table import Table

    rows = history(folder, rules)
    if not rows:
        console.print("Aún no hay lotes registrados en esta carpeta.")
        return
    table = Table(
        "Inicio UTC", "Motor", "Listas", "Tiempo", "Etapa", "p95", "Votos", padding=(0, 0)
    )
    names = {
        "search": "Búsqueda",
        "verify": "Verificación",
        "download": "Descarga",
        "finalize": "Guardado",
    }
    for row in rows:
        stage = row["bottleneck"]
        label = (
            f"{row['accepted']}/{row['reviewed']} · {row['reviewed_precision']:.1%}"
            if row["reviewed"]
            else "—"
        )
        table.add_row(
            row["started"][:16].replace("T", " "),
            row["provider"].replace("heuristic", "Reglas"),
            f"{row['statuses'].get('downloaded', 0)}/{row['count']}",
            f"{row['seconds']:.1f} s",
            names.get(stage, "—"),
            f"{row['stages'][stage]['p95']:.0f} ms" if stage else "—",
            label,
        )
    console.print(table)
    console.print("Votos · aceptadas sobre revisadas para la misma decisión y grabación.")
    last = rows[0]
    usage = last["usage"]
    console.print(
        f"Último lote · {last['reviews']} para revisar · {usage.get('cached_pools', 0)} búsquedas en caché · "
        f"{usage.get('model_cache_hits', 0)} evaluaciones reutilizadas"
    )
    console.print(
        f"{usage.get('model_questions_sent', 0)} preguntas enviadas · {usage.get('model_questions_saved', 0)} repetidas omitidas · "
        f"{last['resources'].get('changes', 0)} ajustes de concurrencia"
    )
