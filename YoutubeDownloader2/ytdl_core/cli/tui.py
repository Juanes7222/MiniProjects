"""Interactive terminal dashboard. The Textual event loop owns all view state."""

from __future__ import annotations

import csv
import sqlite3
import time
from collections import Counter, defaultdict, deque
from pathlib import Path
from queue import Empty
from typing import Any, ClassVar

from rich.text import Text
from textual import events
from textual.app import App, ComposeResult, SystemCommand
from textual.binding import Binding, BindingType
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.theme import Theme
from textual.widgets import Button, DataTable, Footer, Input, RichLog, Static

from ..state import PRESENT_STATUSES
from ..utils import normalize_title, sanitize_filename
from .review import _play_clip, _stop_player
from .review_status import file_missing, recording_alert
from .tui_detail import details, label
from .tui_events import Pair, TerminalEvents, failure_code, plain
from .tui_workers import FILTER_WAIT, VIEWS as WORKER_VIEWS, Workers, Throughput, clock
from .tui_session import History, Monitor, feedback, library, run_batch

VIEWS = ("Descargas", "Revisión", "Biblioteca", "Historial", "Ajustes")
FILTERS = ("Todas", "En curso", "Con alertas", "Fallidas", "Completadas", "En espera o sin avance")
HELP = """1–5     Cambiar de vista
6       Abrir pendientes de la auditoría
↑ ↓     Elegir canción    ·    Tab cambia el foco
/       Buscar por título, artista, fuente o estado
W       Todas → En curso → En espera o sin avance → Fallidas
F       Alternar filtro en la cola
⚠       Alerta sobre la grabación · Estado indica qué ocurrió con el archivo
Intro   Ampliar el detalle    ·    Esc vuelve o limpia
[ ]     Comparar candidatos    ·    ↑ ↓ desplazan el detalle
C       Comparación A/B, escuchar, buscar y elegir
E       Ver fallidas · [ ] explorar · A descargar la resaltada
        C abre la lista · ↑ ↓ cambiar A · 1/2 oír · S buscar más
        Intro o A descarga A · B descarga B sin detener el lote
< >     Ajustar el ancho del detalle
Z       Ampliar tabla    ·    M modo simple    ·    T tema
El panel indica ocupados/límite, plazas libres, cola y tiempo
medio por etapa. La IA forma parte de la búsqueda.
El signo + indica espera media antes de entrar a la etapa.
P       Pausar la entrada de nuevas canciones
R       Reintentar una descarga fallida sin reemplazar
L       Escuchar o detener un fragmento del archivo local
A / X   Aceptar o rechazar en Revisión con confirmación
F5      Actualizar la biblioteca una vez finalizado el lote
Ctrl+P  Paleta de comandos    ·    Q salir

La puntuación del modelo sirve para ordenar. Solo se muestra
una probabilidad de aceptación si hay calibración disponible."""


class Dialog(ModalScreen[bool]):
    BINDINGS = [("escape", "cancel", "Volver"), ("q", "cancel", "Volver")]

    def __init__(self, message, confirm=""):
        super().__init__()
        self.message = message
        self.confirm = confirm

    def compose(self):
        with Vertical(id="dialog"):
            with VerticalScroll():
                yield Static(Text(self.message))
            with Horizontal():
                yield Button("Volver  Esc", id="cancel")
                if self.confirm:
                    yield Button(self.confirm, id="yes", variant="warning")

    def action_cancel(self):
        self.dismiss(False)

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(event.button.id == "yes")


class Dashboard(App[None]):
    TITLE = "YTDL"
    BINDINGS: ClassVar[list[BindingType]] = [
        Binding("w", "workers", "Trabajos"),
        Binding("slash", "find", "Buscar"),
        Binding("c", "compare", "Comparar"),
        Binding("e", "failures", "Fallidas"),
        Binding("f", "filter", "Filtrar"),
        Binding("p", "pause", "Pausa"),
        Binding("l", "listen", "Oír"),
        Binding("r", "retry", "Reintentar"),
        Binding("question_mark", "guide", "Ayuda"),
        Binding("q", "leave", "Salir"),
        Binding("ctrl+q", "leave", "Salir", priority=True, show=False),
        Binding("ctrl+c", "leave", "Salir", priority=True, show=False),
        *[Binding(str(i), f"view({i})", name, show=False) for i, name in enumerate(VIEWS, 1)],
        Binding("6", "pending_inbox", "Pendientes", show=False),
        *[
            Binding(key, action, "", show=False)
            for key, action in (
                ("a", "judge(True)"),
                ("x", "judge(False)"),
                ("f5", "reload"),
                ("left_square_bracket", "candidate(-1)"),
                ("right_square_bracket", "candidate(1)"),
                ("less_than_sign", "width(-5)"),
                ("greater_than_sign", "width(5)"),
                ("z", "zoom"),
                ("m", "simple"),
                ("t", "themes"),
                ("escape", "back"),
                ("enter", "inspect"),
            )
        ],
    ]
    CSS = """
    Screen { background:$background; color:$text; }
    #top { height:1; margin:1 2 0 2; }
    #brand { width:auto; color:$accent; text-style:bold; }
    #resources { width:1fr; text-align:right; color:$text-muted; }
    #tabs { margin:1 1 0 1; height:1; }
    Button { min-width: 4; height:1; border:none; padding:0 1; width:1fr; background:$surface; color:$text-muted; }
    Button:hover, Button:focus { background:$primary 35%; color:$text; border:none; }
    Button.current { color:$background; background:$accent; text-style:bold; }
    #summary { margin:1 2 0 2; height:1; }
    #workers {margin:0 2; height:1; background:$surface; padding:0 1;}
    #body { height:1fr; padding:0 1; overflow:hidden; }
    #left, #inspect, #log, #settings {
        border:round $primary 50%; border-title-color:$accent; border-title-style:bold;
        border-subtitle-color:$text-muted; background:$surface;
    }
    #left:focus-within, #inspect:focus { border:round $accent; }
    #left { width:1fr; overflow:hidden; }
    #inspect { width:40%; padding:0 1; }
    #text, #options {height:auto;}
    DataTable {height:1fr; width:100%; background:$surface;}
    DataTable > .datatable--header { background:$panel; color:$text-muted; text-style:bold; }
    DataTable > .datatable--cursor { background:$primary 32%; color:$text; text-style:bold; }
    DataTable:focus > .datatable--cursor { background:$primary 50%; color:$text; }
    DataTable > .datatable--odd-row {background:$background 45%;}
    #search {height:3; display:none; border:tall $primary; }
    #empty { display:none; content-align:center middle; height:1fr; color:$text-muted; }
    #log {height:6; margin:0 1; padding:0 1;}
    #settings { display:none; width:100%; padding:1 2; }
    #actions {height:1; margin:0 1; }
    Footer {height:1;}
    Dialog {align:center middle; background:$background 70%;}
    #dialog {width:70; max-width:96%; height:auto; max-height:90%; background:$surface; padding:1 2; border:round $accent;}
    #dialog VerticalScroll {height:auto; max-height:65vh;}
    #dialog Horizontal {height:1; margin-top:1;}
    #dialog Button { background:$panel; color:$text;}
    #dialog Button:focus { background:$primary; }
    #dialog #yes {color:$warning;}
    .short #top, .short #summary, .short #tabs {margin-top:0;}
    """

    def __init__(self, args, config, songs, events_sink: TerminalEvents, dl, log_file=None):
        super().__init__()
        self.register_theme(
            Theme(
                name="nocturno",
                primary="#4085b5",
                secondary="#8c9fff",
                accent="#54e0c1",
                background="#0b121c",
                surface="#101d2b",
                panel="#192c3e",
                foreground="#e3edf7",
                warning="#ffc069",
                error="#ff8489",
                success="#67deb0",
                dark=True,
            )
        )
        self.theme = "nocturno"
        self.args, self.config, self.sink, self.dl = args, config, events_sink, dl
        self.log_file = log_file
        self.songs = {a: list(dict.fromkeys(titles)) for a, titles in songs.items()}
        self.queue: dict[Pair, dict] = {
            (a, s): {} for a, titles in self.songs.items() for s in titles
        }
        self.choices: dict[Pair, list] = {}
        self.timeline: dict[Pair, deque] = defaultdict(lambda: deque(maxlen=32))
        self.speed: dict[Pair, float] = {}
        self.work = Workers()
        self.throughput = Throughput(time.monotonic())
        self.baseline = 0
        self.monitor = Monitor()
        self.resources = ""
        self.history = History(args.output)
        self.records: dict = {}
        self.pending: dict = {}
        self.past: dict = {}
        self.keys: list[Any] = []
        self.positions: dict[Any, int] = {}
        self.view = 2 if args.review else 1
        self.mode = (
            "Simulación"
            if args.dry_run
            else "Verificación"
            if args.verify
            else "Revisión"
            if args.review
            else "Descarga"
        )
        self.running = self.closing = self.simple = self.expanded = self.zoom = False
        self.focused_key: Any = None
        self.choice = self.filter_index = 0
        self.panel_width = 40
        prefs = self.history.preference("appearance")
        if isinstance(prefs, dict):
            if prefs.get("theme") in ("nocturno", "textual-light", "tokyo-night"):
                self.theme = prefs["theme"]
            self.simple = bool(prefs.get("simple"))
            if isinstance(prefs.get("width"), int):
                self.panel_width = max(30, min(55, prefs["width"]))
        self.search_text = ""
        self.started = self.ended = time.monotonic()
        self.player = None
        self.playing: Pair | None = None
        self.rate: deque[int] = deque(maxlen=12)
        self.failure = ""
        self.size_key = (0, 0)
        self.initialized = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static("▰  YTDL   /   " + self.mode.upper(), id="brand")
            yield Static(id="resources")
        with Horizontal(id="tabs"):
            for i, name in enumerate(VIEWS, 1):
                yield Button(f"{i}  {name}", id=f"tab{i}")
            yield Button("6 Pendientes", id="pending-tab")
        yield Static(id="summary")
        yield Static(id="workers")
        with Horizontal(id="body"):
            with Vertical(id="left"):
                yield Input(placeholder="Buscar canción, artista o estado…", id="search")
                yield DataTable(id="list", cursor_type="row", zebra_stripes=True)
                yield DataTable(id="subset", cursor_type="row", zebra_stripes=True)
                yield Static(id="empty")
            with VerticalScroll(id="inspect"):
                yield Static(id="text")
            with VerticalScroll(id="settings"):
                yield Static(id="options")
        yield RichLog(id="log", highlight=False, markup=False, max_lines=500, wrap=False)
        with Horizontal(id="actions"):
            for name, key in (
                ("C Comparar", "compare"),
                ("Detalle", "detail"),
                ("‹ Anterior", "prev"),
                ("Siguiente ›", "next"),
                ("A Aceptar", "accept"),
                ("X Rechazar", "reject"),
                ("M Simple", "simple"),
                ("T Tema", "theme"),
            ):
                yield Button(name, id=key)
        yield Footer()

    def on_mount(self):
        self.home = self.screen
        self.summary_widget = self.query_one("#summary", Static)
        self.resources_widget = self.query_one("#resources", Static)
        self.panel = self.query_one("#workers", Static)
        self.table = self.full = self.query_one("#list", DataTable)
        self.subset = self.query_one("#subset", DataTable)
        self.subset.display = False
        self.cached_layout = None
        self.full_positions = {pair: i for i, pair in enumerate(self.queue)}
        self.search = self.query_one(Input)
        self.left = self.query_one("#left", Vertical)
        self.inspector = self.query_one("#inspect", VerticalScroll)
        self.content = self.query_one("#text", Static)
        self.logbox = self.query_one(RichLog)
        self.logbox.border_title = "Actividad"
        self.logbox.border_subtitle = "Ctrl+P  Comandos"
        self.home.query_one("#settings").border_title = "Preferencias de la biblioteca"
        self.initialized = True
        self.reload_records()
        self.action_view(self.view)
        self.set_interval(0.09, self.drain)
        self.set_interval(1, self.tick)
        self.tick()
        self.note(f"{len(self.queue)} solicitudes únicas · {self.mode}")
        if self.history.error:
            self.note(self.history.error, True)
        if not self.args.review and self.queue:
            if self.mode == "Descarga":
                try:
                    self.history.begin(
                        self.queue, self.args.format, getattr(self.args, "resume_session", None),
                        rules=self.config.SELECTION_RULES,
                    )
                except ValueError as exc:
                    self.failure = str(exc)
                    self.notify(self.failure, severity="error")
                    return
            self.start_work(self.songs)

    def on_unmount(self):
        self.sink.stop()
        _stop_player(self.player)
        self.history.preference(
            "appearance", dict(theme=self.theme, simple=self.simple, width=self.panel_width)
        )
        self.history.close()
        self.monitor.close()

    def start_work(self, songs, retry=False):
        self.started = time.monotonic()
        previous = self.work.elapsed if retry else {}
        self.work = Workers()
        self.work.elapsed = previous
        self.throughput = Throughput(self.started)
        self.baseline = self.completed()
        self.failure = ""
        self.running = True
        self.summary()
        self.run_worker(
            lambda: run_batch(self.args, self.config, self.dl, self.sink, songs, retry), thread=True
        )

    def note(self, message, warn=False, display=True, persist=True):
        stamp = time.strftime("%H:%M:%S")
        line = Text(stamp + "   ", "dim")
        line.append(plain(message), "yellow" if warn else "")
        if display:
            self.logbox.write(line)
        if persist and self.log_file:
            try:
                print(line.plain, file=self.log_file, flush=True)
            except OSError:
                self.log_file = None
                self.notify("Error al escribir el registro", severity="error")

    def tick(self):
        if not self.summary_widget.is_attached:
            return
        if self.player and self.player.poll() is not None:
            self.player = self.playing = None
        if self.running:
            self.refresh_jobs(set(self.work.jobs), timer=True)
        self.rate.append(min(7, int(sum(self.speed.values()) / 524288)))
        graph = "".join("▁▂▃▄▅▆▇█"[n] for n in self.rate)
        self.resources = self.monitor.sample()
        if self.size.width >= 105 and not self.simple:
            inference = [
                r["stage_ms"]["inference"]
                for r in self.queue.values()
                if "inference" in r.get("stage_ms", {})
            ]
            if inference:
                self.resources += f"   IA {sum(inference) / len(inference):.0f} ms"
            self.resources += f"   {graph}  {sum(self.speed.values()) / 2**20:.1f} MiB/s"
        if self.size.width < 105 or len(self.resources) > self.size.width - 30:
            parts = self.resources.split("   ")[:3]
            speed = f"{sum(self.speed.values()) / 2**20:.1f} MiB/s"
            while parts and len("   ".join([*parts, speed])) > self.size.width - 28:
                parts.pop()
            self.resources = "   ".join([*parts, speed])
        self.resources_widget.update(
            Text(self.resources if not self.simple else "", no_wrap=True, overflow="ellipsis")
        )
        self.summary()

    def completed(self):
        return sum(
            row.get("status")
            in ("downloaded", "verified", "skipped", "failed", "preview", "unmatched")
            for row in self.queue.values()
        )

    def worker_panel(self):
        width, height = self.size
        show = self.running and self.view == 1 and not (self.expanded or self.zoom)
        if self.panel.display != show:
            self.panel.display = show
        if not show:
            return
        lines = (
            1
            if self.simple or height < 21
            else 4
            if width >= 110 and height >= 31 and len(self.work.caps) > 1
            else 2
        )
        network = bool(self.work.network) and lines == 4
        if self.panel.styles.height.value != lines + int(network):
            self.panel.styles.height = lines + int(network)
        panel = self.work.panel(
            self.queue,
            time.monotonic(),
            max(1, width - 6),
            lines,
            self.current_theme.accent or "cyan",
            self.current_theme.warning or "yellow",
            not self.sink.ready.is_set(),
        )
        if network:
            panel.append("\n")
            panel.append_text(
                self.work.network_line(
                    time.monotonic(),
                    width - 6,
                    self.current_theme.accent or "cyan",
                    self.current_theme.warning or "yellow",
                )
            )
        self.panel.update(panel)

    def summary(self):
        self.worker_panel()
        counts = Counter(r.get("status") for r in self.queue.values())
        total = len(self.queue)
        done = sum(
            counts[s]
            for s in ("downloaded", "verified", "skipped", "failed", "preview", "unmatched")
        )
        elapsed = int((time.monotonic() if self.running else self.ended) - self.started)
        state = (
            "Cerrando"
            if self.closing
            else "Error"
            if self.failure
            else "Entrada pausada"
            if self.running and not self.sink.ready.is_set()
            else "En curso"
            if self.running
            else "Finalizado"
        )
        accent = self.current_theme.accent or "cyan"
        bar = Text(no_wrap=True, overflow="ellipsis")
        if self.view == 2:
            alerts = sum(bool(candidate.get("suspect")) for candidate in self.pending.values())
            optional = len(self.pending) - alerts
            bar.append(f"{alerts} con alertas", "yellow" if alerts else "dim")
            bar.append(
                f"   ·   {optional} sin confirmar (opcional)   ·   {len(self.records)} registros",
                "dim",
            )
        else:
            bar.append(f"{state}  ", "bold " + accent if not self.failure else "bold red")
            if self.size.width >= 120:
                width = 17
                n = int(width * done / max(1, total))
                bar.append("━" * n, accent)
                bar.append("─" * (width - n), "dim")
            bar.append(f"  {done}/{total}   {elapsed // 60:02d}:{elapsed % 60:02d}   ")
            if self.size.width >= 70 and not self.args.dry_run:
                saved = counts["downloaded"] + counts["verified"]
                bar.append(f"{saved} {'comprobadas' if self.args.verify else 'guardadas'}   ")
            failures = counts["failed"]
            bar.append(
                f"{failures} {'fallo' if failures == 1 else 'fallos'}   ",
                "bold red" if failures else "dim",
            )
            if self.args.dry_run:
                bar.append(
                    f"{counts['unmatched']} sin propuesta",
                    "yellow" if counts["unmatched"] else "dim",
                )
            elif self.mode == "Descarga":
                alerts = sum(
                    row.get("status") in PRESENT_STATUSES and self.has_recording_alert(pair, row)
                    for pair, row in self.queue.items()
                )
                bar.append(f"{'⚠ ' if alerts else ''}{alerts} con alertas", "yellow" if alerts else "dim")

            def extra(message, style="dim"):
                if bar.cell_len + len(message) + 3 <= self.size.width - 2:
                    bar.append(f"   {message}", style)

            if failures and self.size.width >= 110:
                denied = sum(r.get("failure_code") == "http_403" for r in self.queue.values())
                if denied:
                    extra(f"{denied} HTTP 403", "bold yellow")
                if self.mode == "Descarga":
                    extra("E Ver", accent)
            if self.running:
                eta = self.throughput.estimate(
                    time.monotonic(),
                    done - self.baseline,
                    total - done,
                    not self.sink.ready.is_set(),
                )
                if eta and self.size.width >= 75:
                    extra(f"~{eta}")
            if not self.args.dry_run and self.size.width >= 95:
                extra(f"{counts['skipped']} omitidas")
        if self.playing:
            bar.append(f"   ♫ {plain(self.playing[1])}", accent)
        self.summary_widget.update(bar)

    def drain(self):
        dirty = set()
        save = []
        finished = False
        # Keep all per-song timelines. Rendering thousands of intermediate log
        # lines individually would starve keyboard input on a warm cache.
        activity: deque = deque(maxlen=6)
        warnings: deque = deque(maxlen=2)
        stamp = time.strftime("%H:%M:%S")
        for _ in range(4000):
            try:
                kind, key, value = self.sink.messages.get_nowait()
            except Empty:
                break
            if kind == "done":
                finished = True
                break
            if kind == "pools":
                self.work.pools(*value)
                continue
            if kind == "network":
                notice = self.work.network_update(value)
                if notice:
                    self.note(notice, value["action"] in ("reduce", "pause"))
                continue
            if kind == "error":
                self.failure = value
                self.note(value, True)
                self.notify(plain(value), severity="error", timeout=12)
                continue
            if not key:
                event, warn = value, kind == "warn"
            elif key not in self.queue:
                if kind == "progress":
                    self.sink.read_progress(key, value)
                continue
            else:
                dirty.add(key)
                if kind == "progress":
                    now, *data = self.sink.read_progress(key, value)
                    value = data
                else:
                    now, value = value
                if kind == "result":
                    self.work.finish(key, now)
                    self.speed.pop(key, None)
                    if code := failure_code(value):
                        value["failure_code"] = code
                    self.queue[key] = value
                    if self.screen is not self.home and self.can_choose(key, value):
                        self.enable_open_comparison(key, value)
                    manual = value.get("selection_method") == "manual"
                    if manual and value.get("human_verified"):
                        self.pending.pop(key, None)
                        self.records[key] = value
                        self.notify(f"Selección descargada · {plain(key[1])}")
                    elif manual and value.get("status") == "failed":
                        self.notify(
                            f"No se pudo descargar · {plain(key[1])} · C para elegir otra",
                            severity="warning",
                        )
                    save.append(
                        (
                            key,
                            "Selección" if manual else self.mode,
                            value,
                            self.choices.get(key, []),
                        )
                    )
                    event = label(value)
                else:
                    if kind == "candidates":
                        self.choices[key] = value
                        value = f"{len(value)} candidatos"
                    event = self.work.change(key, self.queue[key], kind, value, now)
                    if not event:
                        continue
                self.timeline[key].append((stamp, event))
                warn = (kind == "result" and value.get("status") == "failed") or event.startswith(
                    "Reintento"
                )
                event = f"{event}  ·  {key[0]}  /  {key[1]}"
            if self.log_file:
                self.note(event, warn, display=False)
            (warnings if warn else activity).append(event)
        for message in activity:
            self.note(message, persist=False)
        for message in warnings:
            self.note(message, True, persist=False)
        previous_error = self.history.error
        self.history.save(save)
        if self.history.error != previous_error:
            self.note(self.history.error, True)
        if finished:
            self.running = False
            self.sink.ready.set()
            self.ended = time.monotonic()
            self.speed.clear()
            for pair in self.work.jobs:
                dirty.add(pair)
                self.queue[pair] = {}
            self.work.jobs.clear()
            self.note("Sesión terminada" if not self.failure else self.failure, bool(self.failure))
            if self.closing:
                self.exit()
                return
            self.reload_records()
            if self.view == 1 and self.filter_index in (1, FILTER_WAIT):
                self.filter_index = 0
                if not self.expanded:
                    self.rebuild()
            elif self.view != 1:
                self.rebuild()
        if dirty:
            self.refresh_jobs(dirty)
        if finished:
            self.tick()
        elif dirty:
            self.summary()

    def refresh_jobs(self, dirty, timer=False):
        now = time.monotonic()
        self.speed = {}
        for key, job in self.work.jobs.items():
            if now - job.changed > 4:
                job.speed = 0
            if job.speed:
                self.speed[key] = job.speed
        if self.view != 1 or not dirty:
            return
        if self.table is self.subset and self.cached_layout:
            self.update_rows(self.full, self.full_positions, dirty, timer)
        if self.expanded:
            # Keep an inspected result pinned even if it leaves the current filter.
            if self.selected() in dirty:
                self.render_detail()
            if self.table is self.full and self.cached_layout:
                self.update_rows(self.full, self.full_positions, dirty, timer)
            return
        if (self.filter_index or self.search_text) and any(
            bool(self.visible(pair)) != (pair in self.positions) for pair in dirty
        ):
            self.rebuild()
            return
        self.update_rows(self.table, self.positions, dirty, timer)
        if self.selected() in dirty:
            self.render_detail()

    def update_rows(self, table, positions, dirty, timer):
        for pair in dirty:
            if pair in positions:
                idx = positions[pair]
                for col in ("state", "time", "source"):
                    if col in self.cols and not (timer and col == "source"):
                        value = self.cell(pair, col)
                        if table.get_cell(str(idx), col) != value:
                            table.update_cell(str(idx), col, value)

    def reload_records(self):
        self.records, self.pending = library(self.args, self.config, self.songs)
        if self.args.review:
            for pair in self.queue:
                self.queue[pair] = self.records.get(pair, {"status": "Sin registro"})
        self.past = {
            i: (
                (a, s),
                {
                    "status": status,
                    "source": mode,
                    "date": time.strftime("%d/%m %H:%M", time.localtime(ts)),
                },
            )
            for i, ts, a, s, mode, status in self.history.recent()
        }

    def selected(self):
        i = self.table.cursor_row
        return self.keys[i] if 0 <= i < len(self.keys) else None

    def item(self, key):
        if self.view == 4:
            return self.past[key]
        return key, (self.queue if self.view == 1 else self.records)[key]

    def has_recording_alert(self, pair, row):
        status = row.get("status")
        if status == "preview":
            return bool(row.get("decision_needs_review"))
        if self.view == 1 and status not in PRESENT_STATUSES:
            return False
        audit = self.pending.get(pair, {}).get("audit") if self.view in (2, 3) or not self.running else None
        return recording_alert(row, audit)

    def visible(self, key):
        pair, row = self.item(key)
        if self.view == 1 and self.filter_index:
            status = row.get("status")
            job = self.work.jobs.get(pair)
            if not (
                False,
                job and not job.wait,
                (self.args.dry_run and status == "unmatched") or self.has_recording_alert(pair, row),
                status == "failed",
                status in (*PRESENT_STATUSES, "preview"),
                job and job.waiting(time.monotonic()),
            )[self.filter_index]:
                return False
        return not self.search_text or self.search_text in normalize_title(
            " ".join(
                [
                    *pair,
                    label(row),
                    row.get("source") or "",
                    row.get("matched_title") or row.get("source_title") or "",
                ]
            )
        )

    def cell(self, key, col):
        pair, row = self.item(key)
        state = label(row)
        color = ""
        job = self.work.jobs.get(pair) if self.view == 1 else None
        if col == "state":
            alert = self.view in (1, 2, 3) and self.has_recording_alert(pair, row)
            missing = self.view in (2, 3) and file_missing(self.pending.get(pair, {}).get("audit"))
            if state == "Descargando" and "percent" in row:
                n = round(row["percent"] / 20)
                meter = "━" * n + "─" * (5 - n) if self.cols[col] >= 14 else ""
                state = f"↓ {row['percent']:.1f}% {meter}"
            if job and job.stalled(time.monotonic()):
                state = "⚠ Sin avance"
            if missing:
                state = "Sin archivo"
                color = "#f5af54" if self.current_theme.dark else "#874405"
            elif row.get("status") == "failed" or state == "Rechazada":
                color = "bold #fa8589" if self.current_theme.dark else "bold #9b2735"
            elif alert or (job and job.waiting(time.monotonic())) or state == "Sin propuesta":
                color = "#f5af54" if self.current_theme.dark else "#874405"
                if alert and row.get("status") in PRESENT_STATUSES:
                    state = f"{state} ⚠" if self.cols[col] >= 12 else f"⚠{state}"
            elif state == "En cola":
                color = "dim"
            elif state != "Omitida":
                color = self.current_theme.accent if self.current_theme.dark else "#006954"
        data = {
            "state": state,
            "song": pair[1],
            "artist": pair[0],
            "source": row.get("source") or "—",
            "date": row.get("date"),
            "time": clock(time.monotonic() - job.start)
            if job
            else (clock(self.work.elapsed[pair]) if pair in self.work.elapsed else "—"),
        }
        result = Text(plain(data[col]), style=color, no_wrap=True)
        result.truncate(self.cols[col], overflow="ellipsis")
        return result

    def rebuild(self):
        old = self.selected()
        idx = self.table.cursor_row
        # Retain the large queue while W switches between small live subsets.
        # Textual measures every row when inserted, even with fixed columns.
        big = self.view == 1 and len(self.queue) >= 300
        use_subset = big and (self.filter_index or self.search_text)
        target = self.subset if use_subset else self.full
        focused = self.table.has_focus
        if target is not self.table:
            self.table.display = False
            self.table = target
        if not big:
            self.cached_layout = None
        self.keys = []
        if self.view == 5:
            self.options()
            return
        data = (self.queue, self.pending, self.records, self.past)[self.view - 1]
        if self.view == 1 and self.filter_index in (1, FILTER_WAIT):
            data = self.work.jobs
        self.keys = [key for key in data if self.visible(key)]
        self.positions = {key: i for i, key in enumerate(self.keys)}
        width = self.size.width - 9
        if self.inspector.display and not self.expanded:
            width -= int((self.size.width - 2) * self.panel_width / 100)
        self.cols = {}
        if self.view == 4:
            self.cols["date"] = 11
        if self.view == 1 and width >= 54:
            self.cols["time"] = 6
        if width >= 83:
            self.cols["source"] = 12
        self.cols["state"] = min(15, max(11, width // 4))
        room = max(18, width - sum(self.cols.values()) - 2 * (len(self.cols) + 2))
        self.cols["artist"] = int(room * 0.45)
        self.cols["song"] = room - self.cols["artist"]
        titles = {
            "date": "Fecha",
            "time": "Tiempo",
            "source": "Acción" if self.view == 4 else "Fuente",
            "state": "Estado",
            "artist": "Artista",
            "song": "Canción",
        }
        layout = (self.theme, tuple(self.cols.items()))
        if self.cached_layout != layout:
            self.cached_layout = None
        if use_subset or not self.cached_layout:
            self.table.clear(columns=True)
            for col, w in self.cols.items():
                self.table.add_column(titles[col], key=col, width=w)
            for i, key in enumerate(self.keys):
                self.table.add_row(*(self.cell(key, c) for c in self.cols), key=str(i))
            if big and not use_subset:
                self.cached_layout = layout
        title = (
            FILTERS[self.filter_index]
            if self.view == 1 and self.filter_index
            else VIEWS[self.view - 1]
        )
        self.left.border_title = f"{title}   {len(self.keys)}"
        self.left.border_subtitle = (
            ("W Trabajos" if self.running else FILTERS[self.filter_index])
            if self.view == 1
            else "Últimos 2.000"
            if self.view == 4
            else "F5 Actualizar"
        )
        empty = self.home.query_one("#empty", Static)
        empty.update(
            "Sin fallos pendientes · E para volver"
            if self.view == 1 and self.filter_index == 3 and not self.search_text
            else "Sin coincidencias"
            if self.search_text or self.filter_index
            else ("Cola vacía", "Sin pendientes", "Sin registros", "Sin actividad guardada")[
                self.view - 1
            ]
        )
        empty.display = not self.keys
        self.table.display = bool(self.keys)
        if self.keys:
            if focused:
                self.table.focus()
            self.table.move_cursor(
                row=self.positions.get(old, min(idx, len(self.keys) - 1)), animate=False
            )
        self.render_detail()

    def render_detail(self):
        key = self.selected()
        if key != self.focused_key:
            self.focused_key = key
            self.choice = 0
            self.inspector.scroll_home(animate=False)
        self.inspector.border_title = "Inspector"
        self.inspector.border_subtitle = "Esc Volver" if self.expanded else "Intro Ampliar"
        if not key:
            self.content.update(Text("Selecciona una canción", style="dim"))
            return
        pair, row = self.item(key)
        if (self.view in (2, 3) or (self.view == 1 and not self.running)) and pair in self.pending:
            pending = self.pending[pair]
            if self.view != 1 or row.get("status") in PRESENT_STATUSES:
                row = dict(
                    row,
                    audit=pending.get("audit"),
                    review_priority=pending.get("priority"),
                    review_reasons=pending.get("reasons"),
                )
        if self.view == 4:
            row = self.history.detail(key)
            candidates = row.get("candidates", [])
        else:
            candidates = self.choices.get(pair, []) if self.view == 1 else []
        if self.can_choose(pair, row):
            self.inspector.border_subtitle = (
                "A Descargar · C Comparar" if candidates else "C Elegir grabación"
            )
        self.choice = min(self.choice, max(0, len(candidates) - 1))
        self.content.update(
            details(
                pair,
                row,
                candidates,
                self.choice,
                self.timeline.get(pair) if self.view == 1 else None,
                self.current_theme.accent or "cyan",
                not self.simple,
                self.work.jobs[pair].describe(time.monotonic(), row)
                if self.view == 1 and pair in self.work.jobs
                else None,
            )
        )

    def options(self):
        args = self.args
        opts = Text()
        for title, fields in [
            (
                "PANTALLA",
                [
                    ("T   Tema", self.theme),
                    ("M   Detalle", "Simple" if self.simple else "Avanzado"),
                    ("< > Ancho", f"{self.panel_width}%"),
                    ("Ctrl+P", "Más comandos"),
                ],
            ),
            (
                "SESIÓN",
                [
                    ("Modo", self.mode),
                    ("Destino", args.output.resolve()),
                    ("Formato", f"{args.format} · {args.quality} kbps"),
                    ("Fuentes", ", ".join(args.sources)),
                    ("Trabajadores", args.workers),
                    ("Huella", args.fingerprint_mode),
                    (
                        "Clasificación",
                        getattr(
                            self.dl, "decision_provider", "heurística" if args.dry_run else "—"
                        ),
                    ),
                    ("Umbral heurístico", args.score_threshold),
                    ("Umbral del modelo", args.decision_threshold),
                ],
            ),
            (
                "DATOS LOCALES",
                [
                    ("Historial", self.history.error or ".ytdl-history.sqlite3"),
                    ("Reglas", self.config.SELECTION_RULES_PATH),
                    ("Equipo", self.resources or "Sin telemetría"),
                ],
            ),
        ]:
            opts.append(title + "\n", "bold " + (self.current_theme.accent or "cyan"))
            for name, val in fields:
                opts.append(f"{name:<22}", "dim")
                opts.append(plain(val) + "\n")
            opts.append("\n")
        self.home.query_one("#options", Static).update(opts)

    def layout_panels(self):
        width, height = self.size
        self.size_key = (width, height)
        self.home.set_class(height < 30, "short")
        settings = self.view == 5
        self.left.display = not settings and not self.expanded
        self.inspector.display = not settings and (
            self.expanded or (not self.simple and not self.zoom and width >= 94)
        )
        self.inspector.styles.width = "100%" if self.expanded else f"{self.panel_width}%"
        self.home.query_one("#settings").display = settings
        self.home.query_one("#compare").display = not settings
        self.logbox.display = height >= 25 and not (
            self.simple or self.expanded or self.zoom or settings
        )
        for i, name in enumerate(VIEWS, 1):
            tab = self.home.query_one(f"#tab{i}", Button)
            tab.label = (
                f"{i}  {name}"
                if width >= 90
                else f"{i} {name}"
                if width >= 80
                else f"{i} {name[:4]}"
            )
            tab.set_class(i == self.view, "current")
        self.home.query_one("#pending-tab", Button).label = (
            "6 Pendientes" if width >= 90 else "6 Pend."
        )
        for name in ("accept", "reject", "prev", "next", "detail"):
            self.home.query_one("#" + name).display = (
                self.view == 2
                if name in ("accept", "reject")
                else self.view in (1, 4)
                if name in ("prev", "next")
                else not settings
            )
        compact = width < 96
        for key, long, short in (
            ("prev", "‹ Anterior", "‹ Ant."),
            ("next", "Siguiente ›", "Sig. ›"),
            ("compare", "C Comparar", "C A/B"),
            ("accept", "A Aceptar", "A Sí"),
            ("reject", "X Rechazar", "X No"),
        ):
            self.home.query_one("#" + key, Button).label = short if compact else long
        self.home.query_one("#simple", Button).label = (
            ("M Avanz." if compact else "M Avanzado") if self.simple else "M Simple"
        )
        self.home.query_one("#detail", Button).label = "Esc Volver" if self.expanded else "Detalle"
        self.worker_panel()
        self.rebuild()

    def on_resize(self, event: events.Resize):
        if self.initialized and self.size_key != tuple(event.size):
            # Textual updates App.size in its own handler after this one.
            self.call_after_refresh(self.resize_panels)

    def resize_panels(self):
        if self.size_key != tuple(self.size):
            self.layout_panels()
            self.tick()

    def action_view(self, index):
        self.view = index
        self.expanded = self.zoom = False
        self.search.value = self.search_text = ""
        self.search.display = False
        self.focused_key = None
        self.filter_index = 0
        if index == 4 or (index in (2, 3) and self.running):
            self.reload_records()
        self.keys = []
        self.layout_panels()
        self.worker_panel()
        self.summary()
        if index == 5:
            self.home.query_one("#settings").focus()
        else:
            self.table.focus()

    def on_data_table_row_highlighted(self, event):
        if self.view != 5 and self.focused_key != self.selected():
            self.render_detail()

    def on_data_table_row_selected(self, event):
        self.action_inspect()

    def on_button_pressed(self, event):
        key = event.button.id
        if key == "pending-tab":
            self.action_pending_inbox()
            return
        if key.startswith("tab"):
            self.action_view(int(key[-1]))
            return
        if self.view != 5:
            self.table.focus()
        actions = {
            "compare": self.action_compare,
            "accept": lambda: self.action_judge(True),
            "reject": lambda: self.action_judge(False),
            "detail": self.action_inspect,
            "prev": lambda: self.action_candidate(-1),
            "next": lambda: self.action_candidate(1),
            "simple": self.action_simple,
            "theme": self.action_themes,
        }
        actions[key]()

    def action_pending_inbox(self):
        from ..pending_review import PendingReviewStore, load_pending_audit
        from .tui_pending import PendingInbox

        if self.screen is not self.home:
            return
        if self.history.db is None:
            self.notify(self.history.error, severity="error")
            return
        try:
            entries = load_pending_audit()
            source = self.args.file
            if not source or source.name.casefold() != "song.json":
                source = Path("song.json")
            inbox = PendingInbox(
                entries, PendingReviewStore(self.history.db), self.history, source, self.args.output
            )
        except (OSError, ValueError, KeyError, csv.Error, sqlite3.Error) as exc:
            self.notify(f"No se pudo abrir la bandeja · {exc}", severity="error")
            return
        self.push_screen(inbox)

    def action_find(self):
        if self.view != 5:
            if self.expanded:
                self.action_inspect()
            self.search.display = True
            self.search.focus()

    def on_input_changed(self, event):
        query = normalize_title(event.value)
        if query != self.search_text:
            self.search_text = query
            self.rebuild()

    def on_input_submitted(self):
        self.table.focus()

    def action_back(self):
        if self.expanded:
            self.action_inspect()
        elif self.search.display:
            self.search.display = False
            self.search.value = ""
            self.table.focus()
        elif self.zoom:
            self.action_zoom()
        else:
            self.action_view(1)

    def action_workers(self):
        if self.view != 1:
            self.action_view(1)
        if self.expanded or self.zoom:
            self.expanded = self.zoom = False
            self.layout_panels()
        index = WORKER_VIEWS.index(self.filter_index) if self.filter_index in WORKER_VIEWS else 0
        self.filter_index = WORKER_VIEWS[(index + 1) % len(WORKER_VIEWS)]
        self.rebuild()
        self.table.focus()

    def action_filter(self):
        if self.view == 1:
            self.filter_index = (self.filter_index + 1) % len(FILTERS)
            self.rebuild()
            self.table.focus()

    def action_candidate(self, step):
        key = self.selected()
        if key and self.view in (1, 4):
            n = len(
                self.choices.get(key, [])
                if self.view == 1
                else self.history.detail(key).get("candidates", [])
            )
            if n:
                if not self.inspector.display:
                    self.action_inspect()
                self.choice = (self.choice + step) % n
                self.render_detail()
                lines = self.content.content.plain.splitlines()
                offset = next(
                    (i for i, line in enumerate(lines) if line.startswith("CANDIDATOS ")), 0
                )
                self.inspector.scroll_to(y=offset, animate=False)
                return
        self.notify("No hay candidatos guardados en esta fila")

    def action_failures(self):
        if self.view != 1:
            self.action_view(1)
        if self.expanded or self.zoom:
            self.expanded = self.zoom = False
            self.layout_panels()
        self.filter_index = 0 if self.filter_index == 3 else 3
        self.rebuild()
        self.table.focus()

    def can_choose(self, pair, current):
        # A historical failure may already have been retried in this batch.
        latest = self.queue.get(pair, self.records.get(pair, current))
        return (
            self.mode in ("Descarga", "Revisión")
            and not self.closing
            and latest.get("status") == "failed"
        )

    def enable_open_comparison(self, pair, current):
        """A search can fail while the user is already comparing its candidates."""
        from .tui_compare import Compare

        screen = self.screen
        if isinstance(screen, Compare) and screen.pair == pair:
            screen.enable_download(
                self.choices.get(pair, []),
                lambda row, rows: self.enqueue_choice(pair, current, row, rows),
            )

    def enqueue_choice(self, pair, current, row, rows):
        if not self.can_choose(pair, current):
            raise ValueError("Esta canción ya cambió de estado.")
        live = self.sink.live_choices
        if not self.running or not live or not live.submit(pair, row):
            return False
        self.choices[pair] = list(rows)
        self.work.elapsed.pop(pair, None)
        if pair not in self.queue:
            self.full_positions[pair] = len(self.queue)
            self.cached_layout = None
        self.queue[pair] = dict(
            status="En cola manual",
            source=row.get("source"),
            final_candidate_id=row["id"],
            matched_title=row.get("title"),
        )
        self.note(f"Selección en cola · {pair[1]} · {row['id']}")
        self.notify(f"En cola manual · {plain(pair[1])}")
        self.rebuild()
        self.summary()
        return True

    def action_compare(self, *, download=False):
        from .tui_compare import Compare

        key = self.selected()
        if not key or self.view == 5:
            return
        pair, current = self.item(key)
        failure = self.can_choose(pair, current)
        live = self.running and failure
        candidates = (
            self.history.detail(key).get("candidates", [])
            if self.view == 4
            else self.choices.get(pair, [])
            if failure and self.view == 1 and self.mode == "Descarga"
            else self.choices.get(pair) or self.history.choices(pair)
        )
        _stop_player(self.player)
        self.player = self.playing = None
        readonly = (self.running or self.view == 4) and not failure

        def finish(outcome):
            if not outcome:
                return
            rows = [r for r in outcome["rows"] if not r.get("local")]
            mode = outcome["mode"]
            if mode == "En cola":
                self.render_detail()
                return
            if not comparison.readonly:
                self.choices[pair] = rows
            if mode == "Ninguno":
                self.note(f"Sin selección · {pair[1]}")
            elif mode:
                self.reload_records()
                row = self.records[pair]
                if pair in self.queue:
                    self.queue[pair] = row
                self.history.save([(pair, mode, row, rows)])
                backup = outcome["backup"]
                message = f"{mode} · {pair[1]}" + (f" · Copia en {backup}" if backup else "")
                self.note(message)
                self.notify(plain(message), timeout=10)
                for warning in outcome["warnings"]:
                    self.notify(plain(warning), severity="warning")
                self.rebuild()
                self.summary()
            self.render_detail()

        comparison = Compare(
            self.args,
            self.config,
            pair,
            {} if live else self.records.get(pair, {}),
            candidates,
            self.choice,
            readonly,
            enqueue=(lambda row, rows: self.enqueue_choice(pair, current, row, rows))
            if live
            else None,
            failure=failure,
            download=download
            and (self.view == 4 or (self.view == 1 and bool(self.choices.get(pair)))),
        )
        self.push_screen(comparison, finish)

    def action_width(self, delta):
        self.panel_width = max(30, min(55, self.panel_width + delta))
        self.layout_panels()

    def action_zoom(self):
        if self.view != 5:
            self.expanded = False
            self.zoom = not self.zoom
            self.layout_panels()
            self.table.focus()

    def action_inspect(self):
        if self.view != 5 and (self.selected() or self.expanded):
            self.expanded = not self.expanded
            self.layout_panels()
            (self.inspector if self.expanded else self.table).focus()

    def action_simple(self):
        self.simple = not self.simple
        self.layout_panels()
        self.tick()

    def action_themes(self):
        themes = ["nocturno", "textual-light", "tokyo-night"]
        self.theme = (
            themes[(themes.index(self.theme) + 1) % len(themes)]
            if self.theme in themes
            else themes[0]
        )
        self.rebuild()
        self.summary()

    def action_guide(self):
        self.push_screen(Dialog(HELP))

    def action_reload(self):
        if self.running:
            self.notify("La biblioteca se actualiza al terminar el lote")
            return
        self.reload_records()
        self.rebuild()
        self.summary()

    def action_pause(self):
        if not self.running or self.closing:
            self.notify("No hay un lote activo")
            return
        if self.sink.ready.is_set():
            self.sink.ready.clear()
            self.note("Pausa · terminando las canciones en curso")
        else:
            self.sink.ready.set()
            self.note("Lote reanudado")
        self.summary()

    def action_listen(self):
        key = self.selected()
        _stop_player(self.player)
        previous = self.playing
        self.playing = self.player = None
        if not key or self.view == 4 or previous == key:
            return
        row = self.item(key)[1]
        path = Path(row.get("file_path") or "")
        if path.is_file():
            self.player = _play_clip(path.resolve(), self.args.review_clip_seconds)
        if self.player:
            self.playing = key
            self.note("Reproduciendo · " + key[1])
        else:
            self.notify("Se necesita un archivo local reproducible y ffplay")
        self.summary()

    def action_judge(self, accepted):
        key = self.selected()
        if not key or self.view == 5:
            return
        if accepted and self.can_choose(*self.item(key)):
            self.action_compare(download=True)
            return
        if self.args.dry_run or self.args.verify:
            self.notify("Solo consulta · la simulación y la verificación no descargan audio")
            return
        if self.view != 2 or self.running:
            self.notify(
                "A descarga un candidato de una canción fallida · E para ver fallidas"
                if accepted
                else "X rechaza archivos locales en Revisión"
            )
            return
        cand = self.pending[key]
        if not cand["path"]:
            self.notify("No hay archivo local para confirmar")
            return

        def save(ok):
            if not ok:
                return
            _stop_player(self.player)
            self.playing = self.player = None
            try:
                feedback(self.args, self.config, cand, accepted)
            except (OSError, ValueError) as exc:
                self.notify(plain(exc), severity="error")
                return
            self.reload_records()
            row = self.records[key]
            self.history.save(
                [
                    (
                        key,
                        "Aceptación" if accepted else "Rechazo",
                        {**row, "status": "verified" if accepted else "rejected"},
                        [],
                    )
                ]
            )
            self.rebuild()
            self.summary()
            self.note(("Aceptada" if accepted else "Rechazada sin borrar") + " · " + key[1])

        title = "Aceptar" if accepted else "Rechazar"
        self.push_screen(
            Dialog(
                f"¿{title} esta grabación?\n\n{plain(key[0])} · {plain(key[1])}\n{plain(cand['entry'].get('source_title') or cand['path'].name)}\n\nSe guardará la decisión y se conservará el archivo.",
                title,
            ),
            save,
        )

    def action_retry(self):
        key = self.selected()
        if (
            self.running
            and self.view == 1
            and key
            and self.mode == "Descarga"
            and self.queue[key].get("status") == "failed"
        ):
            self.action_compare()
            return
        if (
            self.view != 1
            or not key
            or self.running
            or self.args.review
            or self.args.verify
            or self.queue[key].get("status") not in ("failed", "unmatched")
        ):
            self.notify("Selecciona una descarga o simulación fallida tras finalizar el lote")
            return

        def retry(ok):
            if ok:
                folder = self.args.output / sanitize_filename(key[0])
                path = folder / f"{sanitize_filename(key[1])}.{self.args.format}"
                if not self.args.dry_run and (
                    path.exists() or path.with_name(path.name + path.suffix).exists()
                ):
                    self.notify(
                        "Ya hay un archivo en el destino. Revisa la biblioteca.", severity="warning"
                    )
                    return
                self.cached_layout = None
                self.work.elapsed.pop(key, None)
                self.queue[key] = {}
                self.choices.pop(key, None)
                self.rebuild()
                self.start_work({key[0]: [key[1]]}, True)

        self.push_screen(
            Dialog(
                f"¿Reintentar {self.mode.lower()}?\n{plain(key[0])} · {plain(key[1])}", "Reintentar"
            ),
            retry,
        )

    def action_leave(self):
        if self.screen is not self.home or self.closing:
            return
        if not self.running:
            self.exit()
            return

        def stop(ok):
            if ok:
                if not self.running:
                    self.exit()
                    return
                self.closing = True
                self.sink.stop()
                self.summary()

        self.push_screen(
            Dialog(
                "¿Cerrar al terminar las canciones en curso?\nLas que siguen en cola quedarán pendientes.",
                "Cerrar",
            ),
            stop,
        )

    async def action_quit(self):
        self.action_leave()

    def get_system_commands(self, screen):
        yield SystemCommand(
            "Comparar grabaciones", "Escuchar A/B y revisar decisiones", self.action_compare
        )
        for i, name in enumerate(VIEWS, 1):
            yield SystemCommand(name, f"Abrir {name}", lambda i=i: self.action_view(i))
        yield SystemCommand(
            "Pendientes de la auditoría", "Filtrar solicitudes y guardar resoluciones",
            self.action_pending_inbox,
        )
        for title, cmd in [
            ("Buscar en la tabla", self.action_find),
            ("Ampliar el inspector", self.action_inspect),
            ("Pausar o reanudar", self.action_pause),
            ("Cambiar tema", self.action_themes),
            ("Alternar trabajos y esperas", self.action_workers),
            ("Modo simple o avanzado", self.action_simple),
            ("Reintentar", self.action_retry),
            ("Ver fallidas", self.action_failures),
            ("Escuchar", self.action_listen),
            ("Ayuda", self.action_guide),
            ("Salir", self.action_leave),
        ]:
            yield SystemCommand(title, "YTDL", cmd)
