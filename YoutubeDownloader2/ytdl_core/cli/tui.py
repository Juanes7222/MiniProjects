"""Interactive terminal dashboard. The Textual event loop owns all view state."""

from __future__ import annotations

import asyncio
import csv
import sqlite3
import threading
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
from textual.widgets import Button, DataTable, Input, RichLog, Static, OptionList

from ..matching import media_id, platform
from ..state import PRESENT_STATUSES, load_state
from ..utils import normalize_title, sanitize_filename
from .review import _feedback_lock, _play_clip, _stop_player, clip_length, clip_start_failed
from .review_status import file_missing, manually_confirmed, recording_alert, reviewed_entry
from .tui_batch import POLICIES, DownloadPlan, previous_failures
from .tui_detail import FAILURES, details, label
from .tui_events import Pair, TerminalEvents, failure_code, plain
from .tui_review import (
    ReviewPass,
    download_error,
    reasons as review_reasons,
    review_card,
    review_items,
)
from .tui_workers import FILTER_WAIT, VIEWS as WORKER_VIEWS, Workers, Throughput, clock
from .tui_session import History, Monitor, feedback, library, run_batch

VIEWS = ("Descargas", "Revisar grabaciones", "Biblioteca", "Historial", "Ajustes")
FILTERS = (
    "Todas",
    "En curso",
    "Con alertas",
    "Fallidas",
    "Completadas",
    "En espera o sin avance",
    "Omitidas",
)
HELP = """1–5     Cambiar de vista
6       Solicitudes pendientes de la auditoría
↑ ↓     Elegir canción    ·    Tab cambia el foco
/       Buscar por título, artista, fuente o estado
W       Todas → En curso → En espera o sin avance → Fallidas
F       Cambiar filtro en Descargas o Revisar grabaciones
⚠       Biblioteca conserva las alertas aunque el lote omita la canción
        Tu elección indica que ya confirmaste esa grabación
        Ejecución muestra el progreso y el resultado de este lote
Intro   Ampliar el detalle    ·    Esc vuelve o limpia
[ ]     Comparar candidatos    ·    ↑ ↓ desplazan el detalle
C       Comparación A/B, escuchar, buscar y elegir
E       Ver fallidas · [ ] explorar · A elegir la resaltada
        C abre la lista · ↑ ↓ cambiar A · 1/2 oír · S buscar más
        Intro selecciona · R confirmar · Ctrl+D descarga directa
< >     Ajustar el ancho del detalle
Z       Ampliar tabla    ·    M modo simple    ·    T tema
El panel indica ocupados/límite, plazas libres, cola y tiempo
medio por etapa. La IA forma parte de la búsqueda.
El signo + indica espera media antes de entrar a la etapa.
P       Pausar la entrada de nuevas canciones
R       Reintentar una descarga fallida sin reemplazar
L       Escuchar o detener un fragmento del archivo local
B       Revisión parcial (alertas y fallos) o completa
J       Cambios en segundo plano y errores · J vuelve a la cola
Q y P   Guardar los cambios pendientes y salir · se reanudan al abrir
A / X   Aceptar o rechazar sin borrar · C comparar o cambiar
N       Marcar vista y avanzar sin aprobar la grabación
D       Ver revisadas · E ver fallidas · S retoma una revisada
Ctrl+R  Reiniciar el avance de revisión del alcance actual
S / U   Aplazar o retomar / deshacer la última decisión
V       Revisión rápida sin confirmación · O escucha automática
G       Mostrar u ocultar el registro de actividad
F5      Actualizar la biblioteca una vez finalizado el lote
Ctrl+P  Paleta de comandos    ·    Q salir

La puntuación del modelo sirve para ordenar. Solo se muestra
una probabilidad de aceptación si hay calibración disponible."""


class Dialog(ModalScreen[bool]):
    BINDINGS = [
        ("escape,q,n", "cancel", "Volver"),
        ("enter,s", "accept", "Confirmar"),
        ("left", "focus_cancel", "Volver"),
        ("right", "focus_confirm", "Confirmar"),
    ]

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
                    yield Button(f"{self.confirm} · Intro", id="yes", variant="warning")

    def on_mount(self):
        self.action_focus_confirm()

    def action_focus_confirm(self):
        if self.confirm:
            self.query_one("#yes", Button).focus()

    def action_focus_cancel(self):
        self.query_one("#cancel", Button).focus()

    def action_accept(self):
        self.dismiss(bool(self.confirm))

    def action_cancel(self):
        self.dismiss(False)

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss(event.button.id == "yes")


class ReviewExit(ModalScreen[str | None]):
    BINDINGS = [
        ("escape,q", "back", "Volver"),
        ("p", "pause", "Guardar y salir"),
        ("left", "app.focus_previous", "Anterior"),
        ("right", "app.focus_next", "Siguiente"),
    ]

    def compose(self):
        with Vertical(id="dialog"):
            yield Static(
                "¿Qué hacer con las descargas de revisión?\n\n"
                "Guardar y salir conserva las versiones elegidas. Se reanudarán "
                "al abrir esta biblioteca.\n"
                "Si esperas y alguna falla, el panel seguirá abierto."
            )
            with Horizontal():
                yield Button("Volver · Esc", id="cancel")
                yield Button("Guardar y salir · P", id="pause-changes")
                yield Button("Esperar · Intro", id="yes")

    def on_mount(self):
        self.query_one("#yes", Button).focus()

    def action_back(self):
        self.dismiss(None)

    def action_pause(self):
        self.dismiss("pause")

    def on_button_pressed(self, event):
        event.stop()
        self.dismiss({"yes": "wait", "pause-changes": "pause"}.get(event.button.id))


class Reasons(ModalScreen[str | None]):
    BINDINGS = [("escape", "back", "Volver")]
    DEFAULT_CSS = """
    Reasons {align:center middle; background:$background 70%;}
    Reasons OptionList {width:75%; height:auto; max-height:80%; border:round $accent;}
    """

    def __init__(self, reasons):
        super().__init__()
        self.reasons = reasons

    def compose(self):
        options = OptionList(
            *(Text(f"{reason} ({count})") for reason, count in self.reasons.items())
        )
        options.border_title = "Motivo de revisión · Esc volver"
        yield options

    def action_back(self):
        self.dismiss(None)

    def on_option_list_option_selected(self, event):
        self.dismiss(list(self.reasons)[event.option_index])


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
                ("s", "defer"),
                ("u", "undo"),
                ("v", "fast"),
                ("b", "scope"),
                ("n", "seen"),
                ("d", "reviewed"),
                ("j", "changes"),
                ("ctrl+r", "reset_review"),
                ("o", "autoplay"),
                ("g", "activity"),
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
    #left DataTable {height:1fr; width:100%; background:$surface;}
    DataTable > .datatable--header { background:$panel; color:$text-muted; text-style:bold; }
    DataTable > .datatable--cursor { background:$primary 32%; color:$text; text-style:bold; }
    DataTable:focus > .datatable--cursor { background:$primary 50%; color:$text; }
    DataTable > .datatable--odd-row {background:$background 45%;}
    #search {height:3; display:none; border:tall $primary; }
    #empty { display:none; content-align:center middle; height:1fr; color:$text-muted; }
    #log {height:6; margin:0 1; padding:0 1;}
    #settings { display:none; width:100%; padding:1 2; }
    #actions {height:1; margin:0 1; }
    #filters {height:1; margin:0 1;}
    #filters Button, #actions Button, #tabs Button {padding:0; text-wrap:nowrap;}
    #filters Button {width:1fr;}
    #review-tools {display:none; height:1; margin:0 1;}
    #review-tools Button {width:1fr; padding:0; text-wrap:nowrap;}
    #review-tools .enabled {color:$accent; text-style:bold;}
    #actions Button {width:auto; padding:0 1; color:$text;}
    #actions {align-horizontal:center;}
    #actions Button:hover, #actions Button:focus {background:$primary;}
    #actions .primary {color:$accent; text-style:bold;}
    #actions .danger {color:$error;}
    #progress {margin:0 2; height:1; color:$accent;}
    Dialog, ReviewExit {align:center middle; background:$background 70%;}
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
        self.excluded = 0
        self.monitor = Monitor()
        self.resources = ""
        self.history = History(args.output)
        self.records: dict = {}
        self.live_records: dict[Pair, dict] = {}
        self.previous: dict[Pair, str] = {}
        self.failure_policy = getattr(args, "failure_policy", "retry")
        self.retry_reasons: frozenset[str] = getattr(args, "retry_reasons", frozenset())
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
        self.play_start = 0.0
        self.play_seconds = 0.0
        self.play_retried = False
        self.rate: deque[int] = deque(maxlen=12)
        self.failure = ""
        self.size_key = (0, 0)
        self.initialized = False
        self.contexts: dict[int, tuple] = {}
        self.trail: list[int] = []
        self.review_filter = 0
        self.changes_context = (0, None)
        self.review_reason = ""
        self.review = ReviewPass(args, self.history, self.songs)
        self.review_stop = threading.Event()
        self.deferred = self.review.deferred
        self.fast = self.autoplay = False
        self.auto_timer = None
        self.undo = None
        self.last_actions = ()
        self.last_review = ""
        self.filter_labels = ()
        self.review_done = self.review.done
        self.log_mode = None
        self.has_warning = False

    def compose(self) -> ComposeResult:
        with Horizontal(id="top"):
            yield Static("▰  YTDL   /   " + self.mode.upper(), id="brand")
            yield Static(id="resources")
        with Horizontal(id="tabs"):
            for i, name in enumerate(VIEWS, 1):
                yield Button(f"{i}  {name}", id=f"tab{i}")
            yield Button("6 Pendientes", id="pending-tab")
        with Horizontal(id="review-tools"):
            yield Button("B Parcial", id="partial")
            yield Button("B Completa", id="full")
            yield Button("V Rápida", id="quick")
            yield Button("O Auto", id="auto")
            yield Button("Ctrl+R Reiniciar", id="restart")
        yield Static(id="progress")
        yield Static(id="summary")
        with Horizontal(id="filters"):
            for i in range(len(FILTERS)):
                yield Button(id=f"filter-{i}")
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
            for name in (
                "detail",
                "compare",
                "listen",
                "accept",
                "reject",
                "defer",
                "seen",
                "undo",
                "retry",
                "pause",
                "fast",
                "autoplay",
                "find",
                "prev",
                "next",
                "simple",
                "themes",
                "activity",
                "guide",
                "leave",
            ):
                yield Button(
                    id=name,
                    classes="primary"
                    if name in ("accept", "retry")
                    else "danger"
                    if name == "reject"
                    else "",
                )

    def on_mount(self):
        self.home = self.screen
        self.actions = {b.id: b for b in self.query("#actions Button")}
        self.filters = list(self.query("#filters Button"))
        self.review_tools = self.query_one("#review-tools")
        self.tabs = list(self.query("#tabs Button"))
        self.summary_widget = self.query_one("#summary", Static)
        self.resources_widget = self.query_one("#resources", Static)
        self.panel = self.query_one("#workers", Static)
        self.table = self.full = self.query_one("#list", DataTable)
        self.subset = self.query_one("#subset", DataTable)
        self.subset.display = False
        self.cached_layout = None
        self.search = self.query_one(Input)
        self.left = self.query_one("#left", Vertical)
        self.inspector = self.query_one("#inspect", VerticalScroll)
        self.content = self.query_one("#text", Static)
        self.logbox = self.query_one(RichLog)
        self.logbox.border_title = "Actividad"
        self.logbox.border_subtitle = "G Ocultar · Ctrl+P Comandos"
        self.home.query_one("#settings").border_title = "Preferencias de la biblioteca"
        self.initialized = True
        self.reload_records()
        work = self.songs
        if (
            self.failure_policy != "retry"
            and self.mode == "Descarga"
            and not (self.args.retry or getattr(self.args, "resume_session", None))
        ):
            plan = DownloadPlan(list(self.queue), self.previous)
            work = plan.select(self.failure_policy, self.retry_reasons)
            selected = {(a, t) for a, titles in work.items() for t in titles}
            if self.failure_policy == "only":
                self.queue = {pair: {} for pair in self.queue if pair in selected}
            else:
                self.excluded = len(self.queue) - len(selected)
                for pair in self.queue.keys() - selected:
                    self.queue[pair] = {
                        "status": "skipped",
                        "excluded": True,
                        "reason": "Fallo anterior omitido por la opción de inicio",
                    }
        if not (self.args.dry_run or self.args.verify):
            self.restore_review_downloads()
        self.full_positions = {pair: i for i, pair in enumerate(self.queue)}
        self.action_view(self.view, back=True)
        if self.view == 2:
            cursor = self.history.preference(self.review.key + ":cursor")
            if (
                isinstance(cursor, list)
                and len(cursor) == 2
                and all(isinstance(v, str) for v in cursor)
            ):
                if tuple(cursor) in self.positions:
                    self.table.move_cursor(row=self.positions[tuple(cursor)], animate=False)
                    self.render_detail()
        self.set_interval(0.09, self.drain)
        self.set_interval(1, self.tick)
        self.tick()
        self.note(f"{len(self.queue)} solicitudes únicas · {self.mode}")
        if self.history.error:
            self.note(self.history.error, True)
        if not self.args.review and work and self.queue:
            reserved = (
                self.review.downloads.keys() | self.review.errors.keys() | self.history.busy_changes
            )
            if self.mode == "Descarga":
                try:
                    self.history.begin(
                        [pair for pair, row in self.queue.items() if not row.get("excluded")],
                        self.args.format,
                        getattr(self.args, "resume_session", None),
                        rules=self.config.SELECTION_RULES,
                        reserved=reserved,
                    )
                except ValueError as exc:
                    self.failure = str(exc)
                    self.notify(self.failure, severity="error")
                    return
            if reserved:
                # The automatic selector must not choose a different version for
                # a song that already has a confirmed manual selection.
                work = {
                    artist: keep
                    for artist, titles in work.items()
                    if (keep := [s for s in titles if (artist, s) not in reserved])
                }
                for pair in self.history.busy_changes & self.queue.keys():
                    self.queue[pair] = dict(status="skipped", reason="Cambio en otra sesión")
                if self.args.update_json and reserved & self.queue.keys():
                    # run_batch must never rewrite the playlist using a filtered subset.
                    self.args.update_json = False
                    self.note(
                        "Se conserva la lista original mientras hay cambios de revisión.", True
                    )
            if work:
                self.start_work(work)
        if self.review.downloads and not self.running:
            self.start_review_downloads()

    def on_unmount(self):
        self.stop_review_downloads()
        self.sink.stop()
        _stop_player(self.player)
        if self.initialized and self.args.review:
            cursor = self.selected() if self.view == 2 else self.contexts.get(2, ("", 0, None))[2]
            self.history.preference(self.review.key + ":cursor", cursor or [])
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
            if warn and not self.has_warning:
                self.has_warning = True
                self.show_activity()
        if persist and self.log_file:
            try:
                print(line.plain, file=self.log_file, flush=True)
            except OSError:
                self.log_file = None
                self.notify("Error al escribir el registro", severity="error")

    def show_activity(self):
        requested = self.has_warning if self.log_mode is None else self.log_mode
        self.logbox.display = (
            requested
            and self.size.height >= 25
            and not (self.simple or self.expanded or self.zoom or self.view == 5)
        )

    def action_activity(self):
        if self.view != 5:
            self.log_mode = not self.logbox.display
            self.show_activity()
            if self.log_mode and not self.logbox.display:
                self.notify("El registro requiere 25 filas y la vista avanzada sin ampliar")

    def tick(self):
        if not self.summary_widget.is_attached:
            return
        if self.player and self.player.poll() is not None:
            key = self.playing
            early = clip_start_failed(time.monotonic() - self.play_start, self.play_seconds)
            failed = self.player.returncode != 0
            self.player = self.playing = None
            if (
                early
                and not self.play_retried
                and key == self.selected()
                and self.screen is self.home
            ):
                self.start_local_clip(key, retry=True)
            elif early or failed:
                self.notify(
                    "No se pudo reproducir el fragmento local. Comprueba el archivo y ffplay."
                )
        if self.running:
            self.refresh_jobs(set(self.work.jobs), timer=True)
        self.rate.append(min(7, int(sum(self.speed.values()) / 524288)))
        self.resources = self.monitor.sample()
        if self.size.width < 105 or self.view != 1:
            self.resources = "   ".join(self.resources.split("   ")[:2])
        elif not self.simple and self.running:
            inference = [
                r["stage_ms"]["inference"]
                for r in self.queue.values()
                if "inference" in r.get("stage_ms", {})
            ]
            if inference:
                self.resources += f"   IA {sum(inference) / len(inference):.0f} ms"
            self.resources += "  " + "".join("▁▂▃▄▅▆▇█"[n] for n in self.rate)
        self.resources_widget.update(
            Text(self.resources if not self.simple else "", no_wrap=True, overflow="ellipsis")
        )
        self.summary()

    def batch_counts(self):
        return Counter(row.get("status") for row in self.queue.values() if not row.get("excluded"))

    def completed(self, counts=None):
        if counts is None:
            counts = self.batch_counts()
        return sum(
            counts[s]
            for s in ("downloaded", "verified", "skipped", "failed", "preview", "unmatched")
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

    def update_controls(self):
        key = self.selected()
        row = self.item(key)[1] if key and self.view != 5 else {}
        review = self.view == 2
        editable = self.review_enabled()
        local = bool(row.get("file_path")) and self.view != 4
        labels = {}
        if self.view == 5:
            labels.update(simple="M Avanzado" if self.simple else "M Simple", themes="T Tema")
        elif self.search.has_focus:
            labels.update(detail="Intro Tabla", find="Esc Limpiar")
        else:
            if key:
                labels.update(
                    detail="Esc Volver" if self.expanded else "↵ Detalle", compare="C A/B"
                )
                if local and (not review or self.review.items[key]["path"]):
                    labels["listen"] = "L Parar" if self.playing == key else "L Oír"
                if editable and self.review.items[key]["path"]:
                    labels.update(accept="A Aceptar", reject="X Rechazar", compare="C Cambiar")
                elif editable:
                    labels["compare"] = "C Elegir versión"
                if editable:
                    labels["defer"] = (
                        "S Retomar"
                        if key in self.deferred or key in self.review_done
                        else "S Aplazar"
                    )
                    if key not in self.review_done:
                        labels["seen"] = "N Vista"
                if (
                    self.view == 1
                    and not (self.args.verify or self.args.review or self.running)
                    and row.get("status") in ("failed", "unmatched")
                ):
                    labels["retry"] = "R Reintentar"
                if (
                    self.view in (1, 4)
                    and self.inspector.display
                    and self.inspector.border_subtitle
                    and "CANDIDATOS " in str(self.content.content)
                ):
                    labels.update(prev="[ Ant.", next="] Sig.")
            if editable:
                if self.undo:
                    labels["undo"] = "U Deshacer"
            if self.running and not self.closing:
                labels["pause"] = "P Pausa" if self.sink.ready.is_set() else "P Reanudar"
            if not self.expanded:
                labels["find"] = "/ Buscar"
        if (
            self.size.height >= 25
            and self.view != 5
            and not (self.simple or self.zoom or self.expanded)
        ):
            labels["activity"] = "G Registro"
        labels.update(guide="? Ayuda", leave="Q Salir")
        if key and self.view != 5 and self.item(key)[0] in self.review.downloads:
            for action in ("accept", "reject", "defer", "listen", "compare", "retry", "seen"):
                labels.pop(action, None)
        if editable and self.size.width < 102:
            for name, compact in {
                "accept": "A Sí",
                "reject": "X No",
                "compare": "C A/B" if local and self.review.items[key]["path"] else "C Elegir",
                "defer": "S Retomar"
                if key in self.deferred or key in self.review_done
                else "S Luego",
                "undo": "U Deshacer",
                "guide": "? Ayuda",
            }.items():
                if name in labels:
                    labels[name] = compact
        signature = (self.size.width, tuple(labels.items()))
        if signature == self.last_actions:
            return
        self.last_actions = signature
        space = self.size.width - 2
        visible = {}
        for name in (
            "guide",
            "leave",
            "undo",
            "accept",
            "reject",
            "pause",
            "retry",
            "listen",
            "compare",
            "defer",
            "seen",
            "detail",
            "find",
            "fast",
            "autoplay",
            "prev",
            "next",
            "simple",
            "themes",
            "activity",
        ):
            if name in labels and len(labels[name]) + 2 <= space:
                visible[name] = labels[name]
                space -= len(labels[name]) + 2
        for name, button in self.actions.items():
            button.display = name in visible
            if button.display:
                button.styles.width = len(visible[name]) + 2
                button.label = Text(visible[name])

    def update_filters(self):
        width = self.size.width
        names = ["Descargas", "Revisar", "Biblioteca", "Historial", "Ajustes", "Solicitudes"]
        if width < 96:
            names = ["Desc.", "Revisar", "Bibl.", "Hist.", "Ajustes", "Solic."]
        elif width >= 150:
            names[1] = "Revisar grabaciones"
            names[5] = "Solicitudes pendientes"
        for i, (tab, name) in enumerate(zip(self.tabs, names), 1):
            count = {
                1: len(self.queue),
                2: len(self.review.waiting()),
                3: len(self.records),
                4: len(self.past),
            }.get(i)
            label = f"{i} {name}"
            if count is not None and len(label) + len(str(count)) + 3 <= (width - 2) // 6:
                label += f" ({count})"
            if str(tab.label) != label:
                tab.label = label
            tab.set_class(i == self.view, "current")
        bar = self.home.query_one("#filters")
        self.review_tools.display = self.view == 2 and not self.zoom
        if self.review_tools.display:
            for button in self.review_tools.query(Button):
                button.set_class(button.id == self.review.scope, "current")
                if button.id in ("partial", "full"):
                    prefix = "✓ " if button.id == self.review.scope else "B "
                    button.label = prefix + ("Parcial" if button.id == "partial" else "Completa")
                if button.id in ("auto", "quick"):
                    enabled = self.autoplay if button.id == "auto" else self.fast
                    button.set_class(enabled, "enabled")
                    title = "O Auto" if button.id == "auto" else "V Rápida"
                    button.label = title + (" ✓" if enabled else " –")
                if button.id == "restart":
                    button.label = "Ctrl+R Reiniciar" if width >= 94 else "^R Reiniciar"
                button.disabled = not self.review_enabled() and button.id not in ("partial", "full")
        bar.display = self.view in (1, 2) and not (self.expanded or self.zoom)
        if not bar.display:
            return
        if self.view == 1:
            totals = [len(self.queue), 0, 0, 0, 0, 0, 0]
            now = time.monotonic()
            for pair, row in self.queue.items():
                status = row.get("status")
                totals[2] += bool(
                    (self.args.dry_run and status == "unmatched")
                    or self.has_recording_alert(pair, row)
                )
                totals[3] += status == "failed"
                totals[4] += status in (*PRESENT_STATUSES, "preview")
                totals[6] += status == "skipped"
            for job in self.work.jobs.values():
                totals[1] += not job.wait
                totals[5] += job.waiting(now)
            titles = ("Todas", "En curso", "Alertas", "Fallidas", "Listas", "Espera", "Omitidas")
            current = self.filter_index
        else:
            counts, remaining, total, deferred = self.review.counts()
            totals = [
                remaining,
                counts["alert"] + counts["missing"],
                counts["failed"],
                deferred,
                None,
                len(self.review.scope_keys() & self.review_done.keys()),
                len(self.review.downloads) + len(self.review.errors),
            ]
            titles = (
                "Por revisar" if width >= 94 else "Cola",
                "Alertas",
                "Fallidas",
                "Aplazadas",
                "Motivo",
                "D Revisadas" if width >= 94 else "D Vistas",
                "J Cambios",
            )
            current = self.review_filter
        signature = (width, titles, tuple(totals), current)
        if self.filter_labels == signature:
            return
        self.filter_labels = signature
        for i, button in enumerate(self.filters):
            button.display = i < len(titles)
            if button.display:
                value = f" {totals[i]}" if totals[i] is not None else " ▾"
                room = (width - 2) // len(titles) - len(value)
                title = titles[i]
                button.label = (
                    title if len(title) <= room else title[: max(1, room - 1)] + "."
                ) + value
                button.set_class(i == current, "current")

    def summary(self):
        self.worker_panel()
        self.update_controls()
        self.update_filters()
        transfers = len(self.review.downloads)
        brand = "▰  YTDL   /   " + self.mode.upper()
        if transfers:
            brand += f"   ↓ {transfers} · J Cambios"
        elif self.review.errors:
            brand += f"   ⚠ {len(self.review.errors)} · J Cambios"
        self.home.query_one("#brand", Static).update(brand)
        counts = self.batch_counts()
        total = sum(counts.values())
        done = self.completed(counts)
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
            kinds, remaining, total, deferred = self.review.counts()
            alerts = kinds["alert"] + kinds["missing"]
            failures = kinds["failed"]
            bar.append(f"{alerts} con alertas", "yellow" if alerts else "dim")
            bar.append(
                f"  ·  {failures} {'fallida' if failures == 1 else 'fallidas'}",
                "bold red" if failures else "dim",
            )
            bar.append(f"  ·  {deferred} {'aplazada' if deferred == 1 else 'aplazadas'}", "dim")
            if self.review.scope == "full" and self.size.width >= 105:
                optional = sum(
                    not c["suspect"] and k not in self.review_done for k, c in self.pending.items()
                )
                bar.append(f"  ·  {optional} sin confirmar (opcional)", "dim")
            if not self.review_enabled():
                bar = Text(
                    "Solo consulta · Las decisiones se habilitan fuera de simulación, verificación o lotes activos.",
                    "dim",
                )
            elif self.review.scope_keys() & self.review_done.keys():
                decisions = Counter(
                    self.review_done[p] for p in self.review.scope_keys() & self.review_done.keys()
                )
                bar = Text("En esta revisión    ", accent)
                bar.append(
                    "   ·   ".join(f"{action}  {n}" for action, n in decisions.most_common())
                )
            elif self.review.scope == "partial":
                bar = Text(
                    "Se guardará tu avance   ·   N marca vista sin aprobar   ·   S deja para después",
                    "dim",
                )
        elif self.view == 1 and self.args.review:
            bar.append("Solo consulta · Estados de la biblioteca")
        else:
            bar.append(f"{elapsed // 60:02d}:{elapsed % 60:02d}   ")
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
                    self.has_recording_alert(pair, row) for pair, row in self.queue.items()
                )
                bar.append(
                    f"{'⚠ ' if alerts else ''}{alerts} con alertas", "yellow" if alerts else "dim"
                )

            def extra(message, style="dim"):
                if bar.cell_len + len(message) + 3 <= self.size.width - 2:
                    bar.append(f"   {message}", style)

            if failures and self.size.width >= 110:
                denied = sum(r.get("failure_code") == "http_403" for r in self.queue.values())
                if denied:
                    extra(f"{denied} HTTP 403", "bold yellow")
                if self.mode == "Descarga":
                    extra("E Ver", accent)
            if not self.args.dry_run:
                extra(f"{counts['skipped']} {'omitida' if counts['skipped'] == 1 else 'omitidas'}")
        progress = self.home.query_one("#progress", Static)
        progress.display = self.view == 2 or (self.view == 1 and not self.args.review)
        if self.view == 2:
            done = len(self.review.scope_keys() & self.review_done.keys())
            state = "Avance"
            suffix = f"  {remaining} por revisar" if remaining else "  Al día"
            if transfers:
                suffix = f"  {remaining} por revisar  ↓ {transfers}"
        else:
            suffix = ""
            if self.running:
                eta = self.throughput.estimate(
                    time.monotonic(),
                    done - self.baseline,
                    total - done,
                    not self.sink.ready.is_set(),
                )
                suffix = f"  {sum(self.speed.values()) / 2**20:.1f} MiB/s" + (
                    f"  ~{eta}" if eta else ""
                )
            if self.excluded:
                suffix += f"  {self.excluded} fuera del lote"
        if progress.display:
            size = max(4, min(38, self.size.width - 45 - len(suffix)))
            ratio = done / total if total else float(self.view == 2)
            filled = int(ratio * size)
            meter = Text(f"{state}  ", style="bold", no_wrap=True, overflow="ellipsis")
            meter.append("━" * filled).append("─" * (size - filled), "dim")
            meter.append(f"  {ratio:.0%}  {done}/{total}{suffix}")
            if self.view == 2 and self.last_review:
                meter.append("  " + plain(self.last_review))
            progress.update(meter)
        if self.view in (3, 4, 5):
            bar = Text(
                {
                    3: f"Biblioteca · {len(self.records)} grabaciones",
                    4: f"Historial · {len(self.past)} decisiones",
                    5: "Preferencias de la biblioteca",
                }[self.view]
            )
        if self.view == 2 and not self.inspector.display:
            bar = self.compact_review_hint()
        if self.playing:
            remaining_seconds = max(
                0, int(self.play_seconds - (time.monotonic() - self.play_start))
            )
            playing = Text(f"♫ {remaining_seconds} s  {plain(self.playing[1])}   ", accent)
            bar = playing.append_text(bar) if self.view == 2 else bar.append_text(playing)
        if self.closing and transfers:
            bar = Text(f"Cierre pendiente · Quedan {transfers} cambios por guardar", "yellow")
        self.summary_widget.update(bar)

    def compact_review_hint(self):
        key = self.selected()
        text = Text(no_wrap=True, overflow="ellipsis")
        if key:
            item = self.review.items[key]
            if key in self.review.downloads:
                job = self.review.downloads[key]
                return Text(
                    f"{self.review.transfer_status(key)} · {plain(job.row.get('title') or job.row['id'])}"
                )
            if key in self.review.errors:
                return Text(
                    "Cambio fallido · " + self.review.errors[key] + " · C para elegir", "yellow"
                )
            text.append("Intro · Detalle   ", self.current_theme.accent or "cyan")
            text.append(plain(review_reasons(item)[0]))
        return text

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
                    if value.get("status") in PRESENT_STATUSES:
                        self.live_records[key] = reviewed_entry(
                            value, key, self.config.SELECTION_RULES, self.manual_choices
                        )
                    if manual and value.get("human_verified"):
                        self.pending.pop(key, None)
                        self.records[key] = value
                        self.entries["::".join(key)] = value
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
            if self.review.downloads:
                self.start_review_downloads()
            if self.view == 1 and self.filter_index in (1, FILTER_WAIT):
                self.filter_index = 0
            if self.view == 1 and self.expanded:
                self.render_detail()
            else:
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
                for col in ("state", "time", "source", "library"):
                    if col in self.cols and not (timer and col in ("source", "library")):
                        value = self.cell(pair, col)
                        if table.get_cell(str(idx), col) != value:
                            table.update_cell(str(idx), col, value)

    def reload_records(self):
        self.entries = load_state(self.args.output, self.config.STATE_FILE)["downloads"]
        self.manual_choices = self.history.manual_choices()
        self.records, self.pending = library(
            self.args, self.config, self.songs, entries=self.entries, history=self.manual_choices
        )
        self.cached_layout = None
        attempts = {}
        self.previous = previous_failures(self.args.output, self.records, attempts=attempts)
        items = review_items(
            self.songs, self.records, self.entries, self.pending, self.previous, attempts
        )
        self.review.load(items, self.additional_changes(items))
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

    def refresh_decision(self, pair, entry, *, replacement=False):
        """A vote changes one entry. Re-audit the full list only for shared evidence."""
        shared = (self.pending.get(pair, {}).get("audit") or {}).get("related")
        if replacement and not shared:
            shared = any(
                other != pair
                and (
                    (entry.get("md5") and entry["md5"] == row.get("md5"))
                    or (
                        media_id(entry)
                        and platform(entry) == platform(row)
                        and media_id(entry) == media_id(row)
                    )
                )
                for other, row in self.records.items()
            )
        if self.args.active_review or shared or self.view == 4:
            self.reload_records()
            return
        key = "::".join(pair)
        self.entries[key] = entry
        songs = {pair[0]: [pair[1]]}
        records, pending = library(self.args, self.config, songs, entries={key: entry})
        self.records.update(records)
        self.pending.pop(pair, None)
        self.pending.update(pending)
        self.review.items.update(review_items(songs, records, self.entries, pending, {}))
        if self.args.review and pair in self.queue:
            self.queue[pair] = records[pair]
        self.cached_layout = None

    def item(self, key):
        if self.view == 2:
            return key, self.review.items[key]["row"]
        if self.view == 4:
            return self.past[key]
        return key, (self.queue if self.view == 1 else self.records)[key]

    def library_row(self, pair):
        saved = self.records.get(pair)
        current = self.queue.get(pair, {})
        # The state writer flushes in batches. A completed transfer can reach
        # the UI before its entry has been written to disk.
        if not self.args.dry_run and (self.running or not saved):
            if current.get("status") in PRESENT_STATUSES:
                return self.live_records.get(pair, current)
            if current.get("status") == "failed" and not saved:
                return current
        if saved:
            return saved
        if pair in self.previous:
            return {"status": "failed", "failure_code": self.previous[pair]}
        return {}

    def library_label(self, pair, *, with_reason=False):
        row = self.library_row(pair)
        if not row:
            return "Sin registro"
        if row.get("status") == "failed":
            if with_reason:
                code = self.previous.get(pair) or failure_code(row)
                if code in FAILURES:
                    return "Fallida · " + FAILURES[code][0]
            return "Fallida"
        audit = self.pending.get(pair, {}).get("audit") if row is self.records.get(pair) else None
        if file_missing(audit):
            return "Sin archivo"
        status = "Tu elección" if manually_confirmed(row) else label(row)
        return status + (" ⚠" if recording_alert(row, audit) else "")

    def execution_label(self, pair, row):
        if self.args.review:
            return "Solo consulta"
        if transfer := self.review.transfer_status(pair):
            return transfer
        if self.mode == "Descarga" and pair in self.previous and not row:
            return "Por reintentar"
        return label(row)

    def has_recording_alert(self, pair, row):
        status = row.get("status")
        if status == "preview":
            return bool(row.get("decision_needs_review"))
        if self.view == 1:
            row = self.library_row(pair)
            if row.get("status") not in PRESENT_STATUSES:
                return False
        audit = self.pending.get(pair, {}).get("audit") if row is self.records.get(pair) else None
        return recording_alert(row, audit)

    def visible(self, key):
        pair, row = self.item(key)
        if self.view == 2:
            candidate = self.review.items[key]
            if self.review_filter == 6:
                return key in self.review.downloads or key in self.review.errors
            if (
                key in self.review.downloads
                or key in self.review.external
                or (self.review.scope == "partial" and key not in self.review.partial)
                or (key in self.review_done) != (self.review_filter == 5)
            ):
                return False
            if self.review_filter == 1 and not candidate["suspect"]:
                return False
            if self.review_filter == 2 and candidate["kind"] != "failed":
                return False
            if self.review_filter == 3 and key not in self.deferred:
                return False
            if self.review_filter == 4 and self.review_reason not in review_reasons(candidate):
                return False
        if self.view == 1 and self.filter_index:
            status = row.get("status")
            job = self.work.jobs.get(pair)
            if not (
                False,
                job and not job.wait,
                (self.args.dry_run and status == "unmatched")
                or self.has_recording_alert(pair, row),
                status == "failed",
                status in (*PRESENT_STATUSES, "preview"),
                job and job.waiting(time.monotonic()),
                status == "skipped",
            )[self.filter_index]:
                return False
        if not self.search_text:
            return True
        saved = self.library_row(pair) if self.view == 1 else {}
        return self.search_text in normalize_title(
            " ".join(
                [
                    *pair,
                    self.execution_label(pair, row) if self.view == 1 else label(row),
                    self.library_label(pair, with_reason=True) if self.view == 1 else "",
                    "tu elección manual" if manually_confirmed(saved or row) else "",
                    "alerta revisar"
                    if self.view == 1 and self.has_recording_alert(pair, row)
                    else "",
                    row.get("source") or saved.get("source") or "",
                    row.get("matched_title") or row.get("source_title") or "",
                ]
            )
        )

    def cell(self, key, col):
        pair, row = self.item(key)
        state = self.execution_label(pair, row) if self.view == 1 else label(row)
        color = ""
        job = self.work.jobs.get(pair) if self.view == 1 else None
        if col == "track":
            title = Text(plain(pair[1]), no_wrap=True)
            artist = Text(plain(pair[0]), "dim", no_wrap=True)
            for part in (title, artist):
                part.truncate(self.cols[col], overflow="ellipsis")
            return title.append("\n").append_text(artist)
        if col == "library":
            saved = self.library_label(pair)
            if saved == "Fallida":
                color = "bold #fa8589" if self.current_theme.dark else "bold #9b2735"
            elif "⚠" in saved or saved == "Sin archivo":
                color = "#f5af54" if self.current_theme.dark else "#874405"
            elif saved == "Sin registro":
                color = "dim"
            return Text(saved, style=color, no_wrap=True)
        if col == "state":
            alert = self.view in (2, 3) and self.has_recording_alert(pair, row)
            missing = self.view in (2, 3) and file_missing(self.pending.get(pair, {}).get("audit"))
            if self.view == 2:
                missing = self.review.items[pair]["kind"] == "missing"
                if transfer := self.review.transfer_status(pair):
                    return Text(
                        transfer,
                        style="bold red" if pair in self.review.errors else "bold cyan",
                        no_wrap=True,
                    )
                if pair in self.review_done:
                    decision = self.review_done[pair]
                    return Text(
                        decision,
                        style="yellow" if decision == "Rechazada" else "green",
                        no_wrap=True,
                    )
            if self.view == 1 and self.args.review:
                return Text("Solo consulta", style="dim")
            if state == "Descargando" and "percent" in row:
                n = round(row["percent"] / 20)
                meter = "━" * n + "─" * (5 - n) if self.cols[col] >= 14 else ""
                state = f"↓ {row['percent']:.1f}% {meter}"
            if job and job.stalled(time.monotonic()):
                state = "⚠ Sin avance"
            if missing:
                state = "Sin archivo"
                color = "#f5af54" if self.current_theme.dark else "#874405"
            elif self.view in (2, 3) and manually_confirmed(row):
                state = (
                    "Tu elección"
                    if not alert
                    else ("Tu elección ⚠" if self.cols[col] >= 13 else "Elegida ⚠")
                )
                color = "yellow" if alert else "green"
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
            else:
                color = "dim"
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
        data = (self.queue, self.review.items, self.records, self.past)[self.view - 1]
        if self.view == 1 and self.filter_index in (1, FILTER_WAIT):
            data = self.work.jobs
        if self.view == 2 and self.review_filter == 6:
            self.keys = [
                key for key in (*self.review.downloads, *self.review.errors) if key in data
            ]
        else:
            self.keys = [key for key in data if self.visible(key)]
        if self.view == 2 and self.review_filter != 6:
            self.keys.sort(key=lambda key: key in self.deferred)
        self.positions = {key: i for i, key in enumerate(self.keys)}
        width = self.size.width - 9
        if self.inspector.display and not self.expanded:
            width -= int((self.size.width - 2) * self.panel_width / 100)
        self.cols = {}
        if self.view == 4:
            self.cols["date"] = 11
        if self.view == 1:
            self.cols["library"] = 14
            self.cols["state"] = 16
        else:
            self.cols["state"] = min(15, max(11, width // 4))
        if self.view == 1 and width >= 72:
            self.cols["time"] = 6
        if width >= (98 if self.view == 1 else 83):
            self.cols["source"] = 12
        room = max(
            8 if self.view == 1 else 18, width - sum(self.cols.values()) - 2 * (len(self.cols) + 2)
        )
        if room < 35:
            self.cols["track"] = room + 2
        else:
            self.cols["artist"] = int(room * 0.45)
            self.cols["song"] = room - self.cols["artist"]
        titles = {
            "track": "Canción / artista",
            "date": "Fecha",
            "time": "Tiempo",
            "source": "Acción" if self.view == 4 else "Fuente",
            "library": "Biblioteca",
            "state": "Ejecución" if self.view == 1 else "Estado",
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
                self.table.add_row(
                    *(self.cell(key, c) for c in self.cols),
                    key=str(i),
                    height=2 if "track" in self.cols else 1,
                )
            if big and not use_subset:
                self.cached_layout = layout
        title = (
            FILTERS[self.filter_index]
            if self.view == 1 and self.filter_index
            else VIEWS[self.view - 1]
        )
        if self.view == 2 and self.review_filter == 4:
            title = self.review_reason
        elif self.view == 2:
            title = (
                "Por revisar",
                "Con alertas",
                "Fallidas",
                "Aplazadas",
                "",
                "Revisadas",
                "Cambios",
            )[self.review_filter]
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
            self.review_empty_message()
            if self.view == 2
            else "Sin fallos pendientes · E para volver"
            if self.view == 1 and self.filter_index == 3 and not self.search_text
            else "Sin coincidencias"
            if self.search_text or self.filter_index or (self.view == 2 and self.review_filter)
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
        self.update_controls()
        self.update_filters()

    def review_empty_message(self):
        if self.review_filter == 6:
            return "Sin cambios pendientes · J para volver"
        if self.review.downloads and not self.review.waiting():
            return "Guardando las versiones elegidas…\nJ para ver las descargas"
        if self.search_text or self.review_filter:
            return "Sin coincidencias · Esc para volver a la cola"
        if self.review_done.keys() & self.review.scope_keys():
            return "Revisión terminada\nConsulta Revisadas o pulsa Ctrl+R para empezar de nuevo"
        if self.review.scope == "partial":
            return "No hay alertas ni fallos\nB para revisar la lista completa"
        return "No hay canciones en esta lista o biblioteca"

    def render_detail(self):
        key = self.selected()
        if key != self.focused_key:
            if self.view == 2 and self.playing and self.playing != key:
                _stop_player(self.player)
                self.playing = self.player = None
            self.focused_key = key
            self.choice = 0
            self.inspector.scroll_home(animate=False)
        self.inspector.border_title = "Inspector"
        self.inspector.border_subtitle = "Esc Volver" if self.expanded else "Intro Ampliar"
        if not key:
            if self.view == 2:
                self.inspector.border_title = "Resumen"
                decisions = Counter(
                    self.review_done[p] for p in self.review.scope_keys() & self.review_done.keys()
                )
                self.content.update(
                    Text(
                        "\n".join(f"{name}   {n}" for name, n in decisions.items())
                        or "Sin decisiones en esta revisión",
                        style="dim",
                    )
                )
            else:
                self.content.update(Text("Selecciona una canción", style="dim"))
            return
        pair, row = self.item(key)
        if self.view == 2 and pair in self.review.downloads:
            job = self.review.downloads[pair]
            self.inspector.border_title = "Cambio en segundo plano"
            self.inspector.border_subtitle = "J · Volver a la cola"
            text = Text(plain(pair[1]) + "\n" + plain(pair[0]) + "\n\n")
            text.append(self.review.transfer_status(pair) + "\n", "bold cyan")
            text.append(plain(job.row.get("title") or job.row["id"]))
            text.append("\n" + plain(job.row.get("channel") or ""), "dim")
            self.content.update(text)
            if not self.inspector.display:
                self.summary_widget.update(self.compact_review_hint())
            return
        if self.view == 2 and not self.expanded:
            self.inspector.border_title = f"Ficha   {self.positions[key] + 1} / {len(self.keys)}"
            self.inspector.border_subtitle = "Intro · Ficha completa"
            self.content.update(
                review_card(
                    pair,
                    self.review.items[key],
                    self.current_theme.accent or "cyan",
                    self.review_done.get(key),
                    self.review.errors.get(key),
                )
            )
            if not self.inspector.display:
                self.summary_widget.update(self.compact_review_hint())
            return
        statuses = None
        if self.view == 1:
            saved = self.library_row(pair)
            library_status = self.library_label(pair, with_reason=True)
            execution = self.execution_label(pair, row)
            if row.get("excluded"):
                execution += " · " + row["reason"]
            elif row.get("status") == "skipped" and row.get("file_path"):
                execution += " · Archivo existente"
            statuses = library_status, execution
            if saved and (
                not row
                or row.get("status") == "skipped"
                or self.args.review
                or (row.get("status") in PRESENT_STATUSES and manually_confirmed(saved))
            ):
                row = saved
                if saved.get("status") == "failed":
                    row = dict(saved, reason=None, failure_code=self.previous.get(pair))
        if (
            self.view in (2, 3) or (self.view == 1 and row is self.records.get(pair))
        ) and pair in self.pending:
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
                "A Elegir · C Comparar" if candidates else "C Elegir grabación"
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
                statuses=statuses,
            )
        )

    def options(self):
        args = self.args
        opts = Text()
        batch = []
        if self.mode == "Descarga":
            batch.append(("Ya guardadas", "Omitir" if args.skip_existing else "Volver a procesar"))
            if not (args.retry or getattr(args, "resume_session", None)):
                batch.append(("Fallos previos", POLICIES[self.failure_policy]))
                if self.failure_policy == "reasons":
                    batch.append(
                        (
                            "Motivos",
                            ", ".join(
                                FAILURES.get(code, ("Otros fallos",))[0]
                                for code in sorted(self.retry_reasons)
                            ),
                        )
                    )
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
                    *batch,
                    ("Destino", args.output.resolve()),
                    (
                        "Formato",
                        f"{args.format} · {args.quality} "
                        + ("p" if args.format == "mp4" else "kbps"),
                    ),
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
        self.show_activity()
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

    def action_view(self, index, back=False):
        if not back and self.view == index:
            return
        if self.keys or self.contexts or not back:
            self.contexts[self.view] = (
                self.search.value,
                self.filter_index,
                self.selected(),
                self.table.scroll_y,
                self.choice,
                self.zoom,
            )
        if not back:
            self.trail = [*self.trail[-19:], self.view]
        if self.view == 2 and index != 2:
            _stop_player(self.player)
            self.playing = self.player = None
        self.view = index
        self.expanded = False
        query, self.filter_index, key, scroll, choice, self.zoom = self.contexts.get(
            index, ("", 0, None, 0, 0, False)
        )
        self.search.value = query
        self.search_text = normalize_title(query)
        self.search.display = bool(query)
        self.focused_key = None
        if index == 4 or (index in (2, 3) and self.running):
            self.reload_records()
        self.keys = []
        self.layout_panels()
        if index == 5:
            self.home.query_one("#settings").focus()
        else:
            self.table.focus()
            if key in self.positions:
                self.table.move_cursor(row=self.positions[key], animate=False, scroll=False)
                self.render_detail()
                self.choice = choice
                self.render_detail()
                self.call_after_refresh(self.table.scroll_to, y=scroll, animate=False, force=True)
        self.summary()

    def on_data_table_row_highlighted(self, event):
        if (
            self.view != 5
            and event.data_table is self.table
            and self.focused_key != self.selected()
        ):
            self.render_detail()
            self.update_controls()
            if self.review_enabled() and self.autoplay:
                if self.auto_timer:
                    self.auto_timer.stop()
                key = self.selected()
                self.auto_timer = self.set_timer(0.18, lambda: self.play_if_current(key))

    def play_if_current(self, key):
        self.auto_timer = None
        if (
            self.screen is self.home
            and self.review_enabled()
            and self.autoplay
            and key
            and key == self.selected()
            and self.playing != key
            and self.review.items[key]["path"]
        ):
            self.action_listen()

    def on_data_table_row_selected(self, event):
        self.action_inspect()

    def on_button_pressed(self, event):
        key = event.button.id
        if key in ("partial", "full"):
            self.action_scope(key)
            return
        if key == "pending-tab":
            self.action_pending_inbox()
            return
        if key.startswith("tab"):
            self.action_view(int(key[-1]))
            return
        if key.startswith("filter-"):
            self.set_filter(int(key[-1]))
            return
        if key in ("find", "detail") and str(event.button.label) in ("Esc Limpiar", "Intro Tabla"):
            if key == "find":
                self.action_back()
            else:
                self.table.focus()
            return
        if self.view != 5:
            self.table.focus()
        actions = {
            "quick": self.action_fast,
            "auto": self.action_autoplay,
            "restart": self.action_reset_review,
            "accept": lambda: self.action_judge(True),
            "reject": lambda: self.action_judge(False),
            "detail": self.action_inspect,
            "prev": lambda: self.action_candidate(-1),
            "next": lambda: self.action_candidate(1),
        }
        if key in actions:
            actions[key]()
        elif key in self.actions:
            getattr(self, f"action_{key}")()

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

    def on_descendant_focus(self, event):
        if self.initialized and event.widget in (self.table, self.search):
            self.update_controls()

    def action_find(self):
        if self.view != 5:
            if self.expanded:
                self.action_inspect()
            self.search.display = True
            self.search.focus()

    def on_input_changed(self, event):
        query = normalize_title(event.input.value)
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
        elif (self.view == 1 and self.filter_index) or (self.view == 2 and self.review_filter):
            self.set_filter(0)
        elif self.trail:
            self.action_view(self.trail.pop(), back=True)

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

    def choose_reason(self):
        reasons = Counter(
            reason
            for pair in self.review.waiting()
            for reason in review_reasons(self.review.items[pair])
        )
        if not reasons:
            self.notify("No hay grabaciones por revisar")
            return

        def choose(reason):
            if reason:
                self.review_reason = reason
                self.review_filter = 4
                self.rebuild()
                self.table.focus()

        self.push_screen(Reasons(reasons), choose)

    def action_filter(self):
        if self.view == 1:
            self.set_filter((self.filter_index + 1) % len(FILTERS))
        elif self.view == 2:
            index = (self.review_filter + 1) % 7
            if index == 4 and not self.review.waiting():
                index = 5
            self.set_filter(index)

    def action_reviewed(self):
        if self.view == 2:
            self.set_filter(0 if self.review_filter == 5 else 5)

    def action_changes(self):
        if self.view != 2:
            self.action_view(2)
            if self.review_filter == 6:
                return
        if self.expanded:
            self.action_inspect()
        if self.review_filter != 6:
            self.set_filter(6)
            return
        self.review_filter, key = self.changes_context
        self.rebuild()
        if key in self.positions:
            self.table.move_cursor(row=self.positions[key], animate=False)
            self.render_detail()
        self.table.focus()

    def set_filter(self, index):
        if self.view == 2:
            if index == 4:
                self.choose_reason()
                return
            if index == 6 and self.review_filter != 6:
                self.changes_context = (self.review_filter, self.selected())
            self.review_filter = index
        elif self.view == 1:
            self.filter_index = index
        else:
            return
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
        if self.view == 2:
            self.set_filter(0 if self.review_filter == 2 else 2)
            return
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

    def action_compare(self, *, select=False):
        from .tui_compare import Compare

        key = self.selected()
        if not key or self.view == 5:
            return
        pair, current = self.item(key)
        if self.closing or pair in self.review.downloads:
            self.notify("Ya hay un cambio en curso · J para verlo")
            return
        reviewing = self.view == 2
        failure = (
            not self.review.items[key]["path"] if reviewing else self.can_choose(pair, current)
        )
        live = self.running and failure and not reviewing
        before = self.keys
        was_partial = key in self.review.partial
        candidates = (
            self.history.detail(key).get("candidates", [])
            if self.view == 4
            else self.choices.get(pair, [])
            if failure and self.view == 1 and self.mode == "Descarga"
            else self.choices.get(pair) or self.history.choices(pair)
        )
        _stop_player(self.player)
        self.player = self.playing = None
        readonly = (self.running or self.view == 4) and not live and (reviewing or not failure)

        def finish(outcome):
            if not outcome:
                return
            rows = [r for r in outcome["rows"] if not r.get("local")]
            mode = outcome["mode"]
            if mode == "En cola":
                if job := outcome.get("download"):
                    self.queue_review_download(job, before)
                    return
                self.render_detail()
                return
            if not comparison.readonly:
                self.choices[pair] = rows
            if mode == "Ninguno":
                self.note(f"Sin selección · {pair[1]}")
            elif mode:
                self.undo = None
                self.last_review = ""
                self.reload_records()
                row = self.records[pair]
                if pair in self.queue and self.queue[pair].get("status") != "skipped":
                    self.queue[pair] = row
                self.history.save([(pair, mode, row, rows)])
                backup = outcome["backup"]
                message = f"{mode} · {pair[1]}" + (f" · Copia en {backup}" if backup else "")
                self.note(message)
                self.notify(plain(message), timeout=10)
                for warning in outcome["warnings"]:
                    self.notify(plain(warning), severity="warning")
                if reviewing:
                    self.review.complete(pair, mode, was_partial)
                    self.last_review = f"{mode} · {pair[1]}"
                    self.advance_review(key, before)
                    return
                self.rebuild()
                self.summary()
            self.render_detail()

        comparison = Compare(
            self.args,
            self.config,
            pair,
            {} if live else self.entries.get("::".join(pair), {}),
            candidates,
            self.choice,
            readonly,
            enqueue=(lambda row, rows: self.enqueue_choice(pair, current, row, rows))
            if live
            else None,
            failure=failure,
            background=self.review if self.review_enabled() else None,
            manual_choices=self.manual_choices,
            select=select and (self.view == 4 or (self.view == 1 and bool(self.choices.get(pair)))),
        )
        self.push_screen(comparison, finish)

    def additional_changes(self, items):
        # J is library-wide. Keep other lists' songs out of this list's progress.
        extra = defaultdict(list)
        for artist, song in (
            self.review.downloads.keys() | self.review.errors.keys()
        ) - items.keys():
            extra[artist].append(song)
        if not extra:
            return {}
        return review_items(extra, self.records, self.entries, self.pending, self.previous)

    def restore_review_downloads(self):
        from .tui_compare import ReviewDownload

        try:
            saved = self.history.claim_changes()
        except sqlite3.Error:
            self.notify("No se pudo abrir la cola de revisión", severity="error")
            return
        if not saved:
            return
        for token, pair, payload in saved:
            entry = self.entries.get("::".join(pair), {})
            try:
                job = ReviewDownload.restore(token, pair, payload, entry, self.config)
            except (ValueError, OSError, KeyError, TypeError, AttributeError):
                self.review.errors[pair] = "La ficha o el archivo cambió. Comprueba la versión."
                if not self.args.review and pair in self.queue:
                    self.queue[pair] = {"status": "failed"}
                if pair in self.review.items:
                    self.review.partial.add(pair)
                self.discard_change(token)
                continue
            self.review.downloads[pair] = job
            self.choices[pair] = job.candidates
        extra = self.additional_changes(self.review.items)
        self.review.external.update(extra)
        self.review.items.update(extra)
        if self.review.errors:
            self.notify("Hay cambios que necesitan revisión · J para verlos", severity="warning")
        if self.review.downloads:
            message = f"Revisión · {len(self.review.downloads)} por reanudar · J para ver cambios"
            self.note(message)
            self.notify(message)

    def discard_change(self, token):
        try:
            self.history.finish_change(token)
        except sqlite3.Error:
            self.notify("No se pudo actualizar la cola de revisión", severity="error")

    def stop_review_downloads(self):
        # Never release a reservation while an installation is publishing its file.
        with _feedback_lock:
            self.review_stop.set()

    def start_review_downloads(self):
        self.run_worker(self.run_review_downloads(), group="review-downloads")

    def queue_review_download(self, job, before):
        pair = job.pair
        if not self.review_enabled() or pair in self.review.downloads:
            return
        start_worker = not self.review.downloads
        self.choices[pair] = job.candidates
        if self.undo and self.undo[0] == pair:
            self.undo = None
        self.review.enqueue(job)
        self.last_review = "En cola · " + pair[1]
        self.note(self.last_review)
        if self.review_filter == 6:
            # Retrying from Changes returns to the song that was being reviewed.
            self.action_changes()
            self.summary()
        else:
            if self.review_filter == 5:
                self.review_filter = 0
            self.advance_review(pair, before)
        if start_worker:
            # The dashboard outlives the A/B modal. One consumer keeps selections
            # in confirmation order and never shares the automatic batch worker.
            self.start_review_downloads()

    async def run_review_downloads(self):
        while self.review.downloads and not self.review_stop.is_set():
            pair, job = next(iter(self.review.downloads.items()))
            self.review.active = pair
            if self.review_filter == 6 and self.view == 2:
                self.rebuild()
            was_partial = pair in self.review.partial
            items = self.review.items
            try:
                if job.installed:
                    entry, backup, warnings = job.old, None, []
                else:
                    entry, backup, warnings = await asyncio.to_thread(
                        job.install, self.args, self.config, self.review_stop
                    )
            except Exception as exc:
                if self.review_stop.is_set():
                    return
                self.closing = False
                self.discard_change(job.token)
                self.review.errors[pair] = download_error(exc)
                if pair not in self.review.external:
                    self.review.partial.add(pair)
                if not self.args.review and pair in self.queue and not self.queue[pair]:
                    self.queue[pair] = {"status": "failed"}
                message = f"Falló el cambio · {plain(pair[1])} · {self.review.errors[pair]}"
                self.note(message, True)
                self.notify(message + " · J para revisar", severity="error")
            else:
                mode = "Reemplazo" if backup or (job.installed and job.version) else "Selección"
                self.previous.pop(pair, None)
                self.refresh_decision(pair, entry, replacement=True)
                if pair in self.queue and self.queue[pair].get("status") != "skipped":
                    self.queue[pair] = entry
                self.review.complete(pair, mode, was_partial or job.partial, job.origin)
                self.history.save([(pair, mode, entry, job.candidates)], change=job.token)
                message = (
                    f"{mode} guardado · {plain(pair[1])}"
                    if mode == "Reemplazo"
                    else f"Selección guardada · {plain(pair[1])}"
                )
                self.note(message + (f" · Copia en {backup}" if backup else ""))
                self.notify(message, timeout=3)
                for warning in warnings:
                    self.notify(plain(warning), severity="warning")
            del self.review.downloads[pair]
            self.review.active = None
            if not self.review.downloads and self.closing:
                self.exit()
                return
            # Completion must never advance the cursor a second time or close
            # another song's comparison, search or confirmation dialog.
            if self.last_review == "En cola · " + pair[1]:
                self.last_review = message
            # A successful change was already removed from the pending list
            # when queued. Keep that table intact unless the library was reloaded.
            if (
                self.view != 2
                or self.review_filter in (5, 6)
                or not self.keys
                or pair in self.review.errors
                or self.review.items is not items
            ):
                was_empty = not self.keys
                self.rebuild()
                if (
                    was_empty
                    and self.keys
                    and self.view == 2
                    and not self.expanded
                    and self.screen is self.home
                    and not self.search.has_focus
                ):
                    self.table.focus()
            self.summary()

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
        if self.auto_timer:
            self.auto_timer.stop()
            self.auto_timer = None
        key = self.selected()
        if key and self.view != 5 and self.item(key)[0] in self.review.downloads:
            return
        same = self.playing == key and self.player and self.player.poll() is None
        _stop_player(self.player)
        self.playing = self.player = None
        if key and self.view != 4 and not same:
            self.start_local_clip(key)
        self.summary()

    def start_local_clip(self, key, *, retry=False):
        row = self.item(key)[1]
        path = Path(row.get("file_path") or "")
        if path.is_file():
            self.player = _play_clip(path.resolve(), self.args.review_clip_seconds)
        if self.player:
            self.play_start = time.monotonic()
            self.play_seconds = clip_length(
                self.args.review_clip_seconds, row.get("duration_seconds")
            )
            self.play_retried = retry
            self.playing = key
            self.note("Reproduciendo · " + key[1])
        else:
            self.notify("Se necesita un archivo local reproducible y ffplay")

    def review_enabled(self):
        return self.view == 2 and not (
            self.running or self.closing or self.args.verify or self.args.dry_run
        )

    def action_scope(self, scope=None):
        if self.view != 2:
            return
        _stop_player(self.player)
        self.playing = self.player = None
        self.review.scope = scope or ("full" if self.review.scope == "partial" else "partial")
        self.review_filter = 0
        self.search.display = False
        self.search_text = self.search.value = ""
        self.last_review = ""
        self.expanded = False
        self.layout_panels()
        self.table.focus()
        self.summary()

    def action_reset_review(self):
        if not self.review_enabled():
            return
        if self.review.downloads:
            self.notify("Podrás reiniciar la revisión cuando terminen los cambios.")
            return

        def reset(ok):
            if ok:
                scope = self.review.scope_keys()
                for pair in list(self.review_done):
                    if pair in scope:
                        self.review_done.pop(pair)
                self.deferred.difference_update(scope)
                self.review.partial = {
                    p
                    for p, item in self.review.items.items()
                    if p not in self.review.external
                    and item["kind"] in ("alert", "failed", "missing")
                }
                self.undo = None
                self.review.save()
                self.action_scope(self.review.scope)

        self.push_screen(
            Dialog(
                "¿Reiniciar esta revisión?\nSe limpiarán las marcas de avance y los aplazamientos de este grupo. Se conservan las decisiones y los archivos.",
                "Reiniciar",
            ),
            reset,
        )

    def action_seen(self):
        key = self.selected()
        if (
            not self.review_enabled()
            or not key
            or key in self.review_done
            or key in self.review.downloads
        ):
            return
        _stop_player(self.player)
        self.playing = self.player = None
        self.undo = (key, None)
        self.review.complete(key, "Vista", key in self.review.partial)
        self.last_review = "Vista · " + key[1]
        self.advance_review(key, self.keys)

    def action_fast(self):
        if self.review_enabled():
            self.fast = not self.fast
            self.summary()
            self.notify(
                "A y X guardan sin confirmar · U deshace la última decisión"
                if self.fast
                else "Confirmación activada"
            )

    def action_autoplay(self):
        if self.review_enabled():
            self.autoplay = not self.autoplay
            if not self.autoplay:
                _stop_player(self.player)
                self.playing = self.player = None
            elif (
                self.selected()
                and self.review.items[self.selected()]["path"]
                and self.playing != self.selected()
            ):
                self.action_listen()
            self.summary()

    def advance_review(self, key, before):
        index = before.index(key)
        following = before[index + 1 :] + before[:index]
        self.rebuild()
        next_key = next(
            (
                k
                for k in following
                if k in self.positions and k not in self.deferred and k not in self.review_done
            ),
            None,
        )
        if next_key:
            self.table.move_cursor(row=self.positions[next_key], animate=False)
            self.render_detail()
            if self.autoplay and self.review.items[next_key]["path"]:
                self.action_listen()
        elif self.keys:
            self.notify("Fin de esta selección · revisa las aplazadas o cambia el filtro")
        if not self.keys:
            self.expanded = False
            if (
                self.review_done.get(key) == "Rechazada"
                and not self.review_filter
                and not self.search_text
            ):
                self.review_filter = 5
            self.layout_panels()
        (self.inspector if self.expanded else self.table).focus()
        self.summary()

    def action_defer(self):
        key = self.selected()
        if not self.review_enabled() or not key or key in self.review.downloads:
            return
        _stop_player(self.player)
        self.player = self.playing = None
        if key in self.deferred or key in self.review_done:
            self.deferred.discard(key)
            self.review_done.pop(key, None)
            if self.undo == (key, None):
                self.undo = None
            if self.review.items[key]["kind"] in ("local", "new"):
                self.review.partial.discard(key)
                self.review.scope = "full"
            self.review_filter = 0
            self.last_review = "Retomada · " + key[1]
            self.review.save()
            self.rebuild()
            self.table.focus()
            self.summary()
        else:
            self.deferred.add(key)
            self.review.save()
            self.advance_review(key, self.keys)

    def action_undo(self):
        if not self.review_enabled() or not self.undo:
            return
        key, change = self.undo
        try:
            if change is not None:
                change.restore(self.args, self.config)
        except (OSError, ValueError) as error:
            self.notify(str(error), severity="error")
            return
        self.undo = None
        self.last_review = "Deshecha · " + key[1]
        self.review_done.pop(key, None)
        _stop_player(self.player)
        self.player = self.playing = None
        if change is not None:
            self.history.save([(key, "Deshacer", change.candidate["entry"], [])])
            self.reload_records()
        self.review.save()
        if key not in self.review.scope_keys():
            self.review.scope = "full"
        if not self.visible(key):
            self.review_filter = 0
            self.search.value = self.search_text = ""
            self.search.display = False
        self.rebuild()
        if key in self.positions:
            self.table.move_cursor(row=self.positions[key], animate=False)
            self.render_detail()
        self.summary()

    def action_judge(self, accepted):
        key = self.selected()
        if not key or self.view == 5:
            return
        if self.closing or self.item(key)[0] in self.review.downloads:
            return
        if accepted and self.view != 2 and self.can_choose(*self.item(key)):
            self.action_compare(select=True)
            return
        if self.args.dry_run or self.args.verify:
            self.notify("Solo consulta · la simulación y la verificación no descargan audio")
            return
        if self.view != 2 or self.running:
            self.notify(
                "A elige un candidato de una canción fallida · E para ver fallidas"
                if accepted
                else "X rechaza archivos locales en Revisión"
            )
            return
        cand = self.review.items[key]
        if not cand["path"]:
            if accepted:
                self.action_compare()
            else:
                self.notify("No hay archivo local · C para elegir una versión")
            return
        was_partial = key in self.review.partial
        if accepted and manually_confirmed(cand["row"]) and key not in self.review_done:
            self.action_seen()
            return

        def save(ok):
            if not ok:
                return
            _stop_player(self.player)
            self.playing = self.player = None
            try:
                change = feedback(self.args, self.config, cand, accepted)
            except (OSError, ValueError) as exc:
                self.notify(plain(exc), severity="error")
                return
            self.undo = (key, change)
            self.refresh_decision(key, change.after)
            self.review.complete(
                key, "Aceptada" if accepted else "Rechazada", was_partial or not accepted
            )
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
            self.last_review = ("Aceptada" if accepted else "Rechazada sin borrar") + " · " + key[1]
            self.note(self.last_review)
            self.advance_review(key, self.keys)

        if self.fast:
            save(True)
            return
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
        if self.review_enabled() and key:
            self.action_compare()
            return
        if self.review.downloads or self.closing:
            self.notify("Espera a que terminen los cambios para iniciar otro lote.")
            return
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
        if self.review.downloads and not self.running:
            earlier_errors = set(self.review.errors)

            def finish_changes(choice):
                if choice == "pause":
                    self.stop_review_downloads()
                    self.exit()
                    return
                if not choice or self.review.errors.keys() - earlier_errors:
                    return
                if not self.review.downloads:
                    self.exit()
                    return
                self.closing = True
                _stop_player(self.player)
                self.playing = self.player = None
                self.summary()

            self.push_screen(ReviewExit(), finish_changes)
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
            "Pendientes de la auditoría",
            "Filtrar solicitudes y guardar resoluciones",
            self.action_pending_inbox,
        )
        if self.review_enabled():
            for title, cmd in [
                ("Cambiar entre parcial y completa", self.action_scope),
                ("Marcar vista sin aprobar", self.action_seen),
                ("Reiniciar el avance de revisión", self.action_reset_review),
                ("Revisión rápida", self.action_fast),
                ("Escucha automática", self.action_autoplay),
                ("Aplazar o retomar", self.action_defer),
                ("Deshacer", self.action_undo),
                ("Filtrar por motivo", self.choose_reason),
            ]:
                yield SystemCommand(title, "Grabaciones", cmd)
        for title, cmd in [
            ("Buscar en la tabla", self.action_find),
            ("Ampliar el inspector", self.action_inspect),
            ("Pausar o reanudar", self.action_pause),
            ("Cambiar tema", self.action_themes),
            ("Filtros", self.action_filter),
            ("Registro de actividad", self.action_activity),
            ("Ampliar tabla", self.action_zoom),
            ("Alternar trabajos y esperas", self.action_workers),
            ("Modo simple o avanzado", self.action_simple),
            ("Reintentar", self.action_retry),
            ("Ver fallidas", self.action_failures),
            ("Escuchar", self.action_listen),
            ("Ayuda", self.action_guide),
            ("Salir", self.action_leave),
        ]:
            yield SystemCommand(title, "YTDL", cmd)
