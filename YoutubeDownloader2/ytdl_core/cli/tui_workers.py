"""Live work, queue delays and throughput. Owned by the Textual event loop."""

from __future__ import annotations

from collections import Counter, deque
from dataclasses import dataclass, field

from rich.text import Text

from .tui_events import Pair

NAMES = {
    "search": "Búsqueda",
    "verify": "Verificación",
    "download": "Descarga",
    "finalize": "Posproceso",
}
ACTIVE = {
    "search": "Buscando",
    "verify": "Verificando",
    "download": "Descargando",
    "finalize": "Posproceso",
}
STALE = 30
FILTER_WAIT = 5
VIEWS = (0, 1, FILTER_WAIT, 3)


def clock(seconds):
    n = max(0, int(seconds))
    return f"{n // 60:02d}:{n % 60:02d}"


def duration(seconds):
    if seconds < 0.001:
        return "<1 ms"
    return f"{seconds * 1000:.0f} ms" if seconds < 0.1 else f"{seconds:.1f} s"


def rate(speed):
    return f"{speed / 2**20:.1f} MiB/s" if speed >= 2**20 else f"{speed / 1024:.0f} KiB/s"


@dataclass
class Job:
    start: float
    changed: float
    stage: str = ""
    entered: float = 0
    wait: str = ""
    target: str = ""
    retry: str = ""
    until: float = 0
    speed: float = 0
    size: int = 0
    total: int = 0
    provider: str = ""
    sources: tuple = ()
    durations: dict = field(default_factory=dict)

    def stalled(self, now):
        return not self.wait and now - self.changed >= STALE

    def waiting(self, now):
        return bool(self.wait) or self.stalled(now)

    def describe(self, now, row):
        lines = [f"Tiempo total  {clock(now - self.start)}"]
        if self.stalled(now):
            lines.append(f"Sin cambios en {clock(now - self.changed)}")
        if self.wait == "retry":
            lines.append(f"{self.retry} · reintento en {clock(self.until - now)}")
        elif self.wait == "released":
            lines.append("Guardando resultado")
        elif self.wait:
            reason = "Espera de recursos" if self.wait == "admission" else "Espera de un worker"
            lines.append(f"{reason} · {clock(now - self.changed)}")
        if self.sources:
            lines.append("Fuentes  " + ", ".join(self.sources))
        if self.provider:
            lines.append("Modelo  " + self.provider)
        if self.size or self.total:
            size = f"{self.size / 2**20:.1f}"
            if self.total:
                size += f" / {self.total / 2**20:.1f}"
            if row.get("status") == "Descargando":
                if self.total:
                    size = f"{row.get('percent', 0):.1f}%  ·  " + size
                size += " MiB" if self.total else " MiB (total desconocido)"
                size += "  ·  " + rate(self.speed)
                if self.speed and self.total > self.size:
                    size += "  ·  ~" + clock((self.total - self.size) / self.speed)
            else:
                size += " MiB"
            lines.append(size)
        for stage, seconds in self.durations.items():
            lines.append(f"✓ {NAMES[stage]}  {duration(seconds)}")
        if self.stage:
            lines.append(f"› {NAMES[self.stage]}  {now - self.entered:.1f} s")
        return lines


class Throughput:
    """A moving window of completed jobs in unpaused time."""

    def __init__(self, start):
        self.history = deque([(0.0, 0)])
        self.last = start
        self.seconds = 0.0
        self.paused = False

    def estimate(self, now, done, remaining, paused):
        if not self.paused:
            self.seconds += max(0, now - self.last)
        self.last = now
        self.paused = paused
        if self.seconds - self.history[-1][0] >= 1:
            self.history.append((self.seconds, done))
        while len(self.history) > 1 and self.seconds - self.history[1][0] >= 60:
            self.history.popleft()
        elapsed = self.seconds - self.history[0][0]
        delta = done - self.history[0][1]
        if not paused and remaining > 0 and elapsed >= 3 and delta >= 2:
            return clock(remaining * elapsed / delta)
        return None


class Workers:
    def __init__(self):
        self.jobs: dict[Pair, Job] = {}
        self.elapsed: dict[Pair, float] = {}
        self.caps: dict[str, int] = {}
        self.admission = None
        self.backlog = 0
        self.counts: Counter[str] = Counter()
        self.seconds: Counter[str] = Counter()
        self.wait_seconds: Counter[str] = Counter()
        self.saturated: dict[str, float] = {}

    def pools(self, caps, total, admission):
        self.caps, self.backlog, self.admission = caps, total, admission

    def leave(self, job, now):
        if job.stage:
            elapsed = max(0, now - job.entered)
            self.counts[job.stage] += 1
            self.seconds[job.stage] += elapsed
            job.durations[job.stage] = elapsed
            job.stage = ""

    def change(self, key, row, kind, data, now):
        job = self.jobs.get(key)
        if job is None:
            job = self.jobs[key] = Job(now, now)
            self.backlog = max(0, self.backlog - 1)
        old = row.get("status")
        if kind == "sources":
            job.sources = data
            return None
        if kind == "progress":
            percent, speed, size, total = data
            if size != job.size or (total and percent != row.get("percent")) or job.wait:
                job.changed = now
            job.speed, job.size, job.total = speed, size or 0, total or 0
            job.wait = ""
            if total:
                row["percent"] = min(100, max(0, percent))
            else:
                row.pop("percent", None)
            label = "Descargando"
        else:
            job.speed = 0
            row.pop("percent", None)
            if kind == "worker":
                stage, state = data
                self.leave(job, now)
                if state == "released":
                    job.wait, job.target = "released", ""
                    return None
                if state == "running":
                    if job.wait:
                        self.wait_seconds[stage] += max(0, now - job.changed)
                    job.stage, job.entered, job.wait, job.target = stage, now, "", ""
                    label = ACTIVE[stage]
                else:
                    if not job.wait:
                        job.changed = now
                    job.wait, job.target = state, stage
                    row["status"] = "Espera · " + NAMES[stage]
                    return None
            elif kind == "retry":
                attempt, limit, job.retry, delay = data
                job.wait, job.until = "retry", now + delay
                label = f"Reintento {attempt}/{limit}"
            else:
                label = data
                job.wait = ""
                if label.startswith("IA · "):
                    job.provider = label[5:]
                if label == "Descargando":
                    job.size = job.total = 0
            job.changed = now
        row["status"] = label
        if label != old:
            return label + (" · " + job.retry if kind == "retry" else "")
        return None

    def finish(self, key, now):
        job = self.jobs.pop(key, None)
        if job:
            self.elapsed[key] = max(0, now - job.start)
            self.leave(job, now)

    def panel(self, rows, now, width, height, accent, warning, paused=False):
        busy: Counter[str] = Counter()
        waiting: Counter[str] = Counter()
        if self.caps:
            waiting[next(iter(self.caps))] = self.backlog
        slow = retries = inference = limited = 0
        for key, job in self.jobs.items():
            status = rows[key].get("status", "")
            if job.stage:
                busy[job.stage] += 1
            elif job.target:
                waiting[job.target] += 1
            slow += job.stalled(now)
            retries += job.wait == "retry"
            limited += job.retry == "HTTP 429" and job.wait == "retry"
            inference += status.startswith("IA · ")
        caps = self.caps
        limits = self.admission.limits.copy() if self.admission else caps
        alerts = []
        if slow:
            alerts.append(f"{slow} sin avance ≥{STALE}s")
        if limited:
            alerts.append(f"{limited} HTTP 429")
        if limits != caps:
            alerts.append("Límite reducido · " + self.admission.pressure)
        lines = []
        for stage, cap in caps.items():
            n, limit, q = busy[stage], limits[stage], waiting[stage]
            full = n >= limit and q > 0 and not (paused and stage == next(iter(caps)))
            if not full:
                self.saturated.pop(stage, None)
            elif now - self.saturated.setdefault(stage, now) >= 5:
                alerts.append(f"{NAMES[stage]} al límite · {q} en espera")
            if height < 3:
                continue
            line = Text()
            line.append(f"{NAMES[stage]:<13}", "bold")
            bars = 6 if width >= 122 else 3
            used = min(bars, round(bars * n / limit))
            line.append("━" * used, accent)
            line.append("─" * (bars - used), "dim")
            line.append(f" {n}/{limit}", accent)
            if limit < cap:
                line.append(f" de {cap}", warning)
            free = max(0, limit - n)
            line.append(f"  {free} {'libre' if free == 1 else 'libres'}  cola {q}", "dim")
            if self.counts[stage]:
                avg = self.seconds[stage] / self.counts[stage]
                line.append("  " + duration(avg))
                if width >= 142 and stage != next(iter(caps)):
                    line.append(f" +{self.wait_seconds[stage] / self.counts[stage]:.1f}s", "dim")
            lines.append(line)
        summary = Text("Actividad  " if width >= 94 else "", style="bold " + accent)
        active = sum(not j.wait for j in self.jobs.values())
        summary.append(f"{active} en curso", "bold")
        for count, name in (
            (inference, "IA"),
            (retries, "reintento" if retries == 1 else "reintentos"),
            (sum(waiting.values()), "en cola"),
        ):
            if count:
                summary.append(f"   {count} {name}", "dim")
        compact = Text()
        if height < 3 and caps:
            for stage in caps:
                compact.append(f"{NAMES[stage][:3]} {busy[stage]}/{limits[stage]}  ")
            if height == 1 or len(compact) + len(summary) + 3 <= width:
                summary.append("   ")
                summary.append_text(compact)
                compact = Text()
        elif not caps and not self.jobs:
            summary.append("   Preparando lote", "dim")
        result = Text(no_wrap=True, overflow="ellipsis")

        def append(line, length):
            line.truncate(length, overflow="ellipsis", pad=True)
            result.append_text(line)

        if alerts and height == 1:
            summary = Text("W  " + "  ·  ".join(alerts), "bold " + warning)
        append(summary, width)
        if height >= 3:
            for i in range(0, len(lines), 2):
                result.append("\n")
                for line in lines[i : i + 2]:
                    append(line, width // 2)
        if height in (2, 4):
            result.append("\n")
            if alerts:
                append(Text("⚠  " + "  ·  ".join(alerts), "bold " + warning), width)
            elif compact:
                append(compact, width)
            else:
                append(
                    Text("W  Alternar trabajos   ·   F  Filtrar   ·   Intro  Inspeccionar", "dim"),
                    width,
                )
        return result
