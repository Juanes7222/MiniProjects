"""Interactive startup without changing the non-interactive CLI's source rules."""

from __future__ import annotations

import json
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Horizontal, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Select, Static, OptionList, SelectionList

from ..config import Config
from ..json_io import write_json_atomic
from .arg_parser import parse_args
from .inputs import pending_session, songs_from_json
from .tui_batch import POLICIES, DownloadPlan
from .tui_detail import FAILURES

MODES = [
    ("Revisar biblioteca", "review"),
    ("Simular búsqueda", "dry-run"),
    ("Verificar archivos", "verify"),
    ("Descargar", "download"),
    ("Reanudar pendientes", "resume"),
    ("Reintentar fallidas", "retry"),
]


class Browser(ModalScreen[Path | None]):
    BINDINGS = [
        ("escape", "cancel", "Volver"),
        ("backspace", "parent", "Subir"),
        ("ctrl+enter", "use_folder", "Usar carpeta"),
    ]
    DEFAULT_CSS = """
    Browser {padding:1 2;}
    Browser #location {height:2; color:#54e0c1;}
    Browser OptionList {height:1fr;}
    Browser Horizontal {height:3;}
    """

    def __init__(self, value, folder, recent):
        super().__init__()
        self.folder = folder
        path = Path(value).expanduser().resolve()
        self.directory = (
            path if path.is_dir() else path.parent if path.parent.is_dir() else Path.cwd()
        )
        self.recent = recent if not folder else []
        self.items = []

    def compose(self):
        yield Static(id="location")
        yield OptionList(id="paths")
        with Horizontal():
            yield Button("Esc Volver", id="cancel")
            yield Button("Subir", id="up")
            if self.folder:
                yield Button("Usar · Ctrl+Intro", id="use", variant="success")

    def on_mount(self):
        self.open_dir(self.directory)

    def open_dir(self, directory):
        try:
            dirs, files = [], []
            for path in directory.iterdir():
                if path.is_dir():
                    dirs.append(path)
                elif not self.folder and path.suffix.lower() == ".json":
                    files.append(path)
        except OSError as exc:
            self.notify(str(exc), severity="error")
            return
        self.directory = directory
        self.query_one("#location", Static).update(Text(str(directory)))
        entries = [("↑ ..", directory.parent)]
        entries += [(f"Reciente · {p}", p) for p in self.recent if p.is_file()]
        entries += [(f"▸ {p.name}", p) for p in sorted(dirs)]
        entries += [(p.name, p) for p in sorted(files)]
        self.items = [p for _, p in entries]
        options = self.query_one(OptionList)
        options.clear_options().add_options([Text(label) for label, _ in entries])
        options.highlighted = 0
        options.focus()

    def action_cancel(self):
        self.dismiss(None)

    def action_parent(self):
        self.open_dir(self.directory.parent)

    def action_use_folder(self):
        if self.folder:
            self.dismiss(self.directory)

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "up":
            self.action_parent()
        else:
            self.dismiss(self.directory if event.button.id == "use" else None)

    def on_option_list_option_selected(self, event):
        path = self.items[event.option_index]
        if path.is_dir():
            self.open_dir(path)
        elif not self.folder:
            self.dismiss(path)


class FailureReasons(ModalScreen[set[str] | None]):
    BINDINGS = [
        ("escape", "cancel", "Cancelar"),
        Binding("enter", "apply", "Aplicar", priority=True),
    ]
    DEFAULT_CSS = """
    FailureReasons {align:center middle; background:#0b121c 80%;}
    FailureReasons > Vertical {width:62; max-width:96%; height:auto; max-height:95%;
        padding:1 2; background:#101d2b; border:round #54e0c1;}
    FailureReasons SelectionList {height:auto; max-height:60vh;}
    FailureReasons Horizontal {height:3;}
    """

    def __init__(self, counts, selected):
        super().__init__()
        self.counts = counts
        self.checked = selected

    def compose(self):
        with Vertical():
            yield Static("Reintentar fallidas · Espacio marca cada motivo")
            yield SelectionList(
                *[
                    (
                        f"{FAILURES.get(code, ('Otros fallos',))[0]} ({count})",
                        code,
                        code in self.checked,
                    )
                    for code, count in self.counts.most_common()
                ]
            )
            with Horizontal():
                yield Button("Cancelar · Esc", id="cancel")
                yield Button("Aplicar · Intro", id="apply", variant="success")

    def action_apply(self):
        if self.focused and self.focused.id == "cancel":
            self.action_cancel()
            return
        self.dismiss(set(self.query_one(SelectionList).selected))

    def action_cancel(self):
        self.dismiss(None)

    def on_button_pressed(self, event):
        event.stop()
        if event.button.id == "apply":
            self.action_apply()
        else:
            self.action_cancel()


class Launcher(App):
    TITLE = "YTDL"
    BINDINGS = [("escape", "quit", "Salir"), ("ctrl+enter", "start", "Abrir")]
    CSS = """
    Screen {align:center middle; background:#0b121c;}
    #form {width:82; max-width:98%; height:auto; max-height:100%; background:#101d2b;
           padding:0 2; border:round #54e0c1; border-title-color:#54e0c1;}
    #form > Horizontal {height:3;}
    #form > Horizontal > Static {width:17; padding-top:1; color:#b8cde0;}
    #form.compact > Horizontal {height:2;}
    #form.compact > Horizontal > Static {padding-top:0;}
    #form.compact Input, #form.compact SelectCurrent, #form.compact Button {
        height:1; border:none;
    }
    #form.compact Select {height:1;}
    #reasons {width:17;}
    Input, Select {width:1fr;}
    Button {width:1fr;}
    #browse-file, #browse-folder {width:14; min-width:10;}
    #form > Horizontal > #units {width:8; padding-left:1;}
    #preview {height:1; color:#b8cde0;}
    #info.error {color:#ff8489;}
    #form > #launch {height:1;}
    #launch Button {height:1; border:none;}
    #info {height:auto; min-height:1; color:#54e0c1;}
    """

    def __init__(self):
        super().__init__()
        self.config = Config()
        self.prefs = Path(".ytdl-terminal.json")
        self.fields = {}
        self.recent = []
        self.preview_timer = None
        self.plan = None
        self.plan_key = None
        self.reasons: set[str] = set()
        try:
            data = json.loads(self.prefs.read_text(encoding="utf8"))
            if isinstance(data, dict):
                if isinstance(data.get("recent"), list):
                    self.recent = [Path(p) for p in data["recent"] if isinstance(p, str)][:5]
                self.fields = {k: v for k, v in data.items() if isinstance(v, str)}
        except (OSError, ValueError):
            pass

    def compose(self) -> ComposeResult:
        c = self.config
        with VerticalScroll(id="form"):
            with Horizontal():
                yield Static("Operación")
                yield Select(MODES, value="review", allow_blank=False, id="mode")
            for key, label, default in [
                ("file", "Lista JSON", "song.json" if Path("song.json").is_file() else ""),
                ("folder", "Biblioteca", c.DEFAULT_OUTPUT_DIR),
            ]:
                with Horizontal():
                    yield Static(label)
                    yield Input(
                        self.fields.get(key, default),
                        id=key,
                        placeholder="Lista JSON" if key == "file" else "Carpeta de destino",
                    )
                    yield Button("Explorar", id="browse-" + key)
            yield Static(id="preview")
            with Horizontal(id="review-options"):
                yield Static("Revisión")
                yield Select(
                    [
                        ("Parcial · Alertas y fallos", "partial"),
                        ("Completa · Todas las canciones", "full"),
                    ],
                    value="partial",
                    allow_blank=False,
                    id="review-scope",
                )
            with Horizontal(id="existing-options"):
                yield Static("Ya guardadas")
                yield Select(
                    [("Omitir archivos válidos", "skip"), ("Volver a procesar", "process")],
                    value="skip",
                    allow_blank=False,
                    id="existing",
                )
            with Horizontal(id="failure-options"):
                yield Static("Fallos previos")
                yield Select(
                    [(name, key) for key, name in POLICIES.items()],
                    value="retry",
                    allow_blank=False,
                    id="failure-policy",
                )
                yield Button("Motivos", id="reasons")
            with Horizontal():
                yield Static("Motor")
                yield Select(
                    [
                        ("Heurística", "heuristic"),
                        ("Decider local", "decider"),
                        ("Kev local", "kev"),
                    ],
                    value="heuristic",
                    allow_blank=False,
                    id="engine",
                )
            with Horizontal():
                yield Static("Formato")
                fmt = self.fields.get("format", c.DEFAULT_FORMAT)
                yield Select(
                    [(x.upper(), x) for x in c.SUPPORTED_FORMATS],
                    value=fmt if fmt in c.SUPPORTED_FORMATS else c.DEFAULT_FORMAT,
                    allow_blank=False,
                    id="format",
                )
                yield Input(
                    self.fields.get("quality", c.DEFAULT_QUALITY), type="integer", id="quality"
                )
                yield Static(id="units")
            with Horizontal():
                yield Static("Trabajadores")
                yield Input(
                    self.fields.get("workers", str(c.DEFAULT_WORKERS)), type="integer", id="workers"
                )
            yield Static(id="info")
            with Horizontal(id="launch"):
                yield Button("Salir · Esc", id="exit")
                yield Button("Abrir · Ctrl+Intro", id="start", variant="success")

    def on_mount(self):
        self.query_one("#form").border_title = " YTDL   /   Nueva sesión "
        self.query_one("#form").set_class(self.size.height < 30, "compact")
        self.refresh_mode()
        self.query_one("#mode").focus()

    def on_resize(self, event):
        self.query_one("#form").set_class(event.size.height < 30, "compact")

    def on_select_changed(self, event):
        if event.select.id in ("mode", "format", "failure-policy", "existing", "review-scope"):
            self.refresh_mode()

    def on_input_changed(self, event):
        if event.input.id in ("file", "folder"):
            self.plan_key = None
            self.reasons.clear()
            if self.preview_timer:
                self.preview_timer.stop()
            self.preview_timer = self.set_timer(0.25, self.preview)
        if self.query_one("#info").has_class("error"):
            self.refresh_mode()

    def preview(self):
        value = self.query_one("#file", Input).value.strip()
        mode = self.query_one("#mode", Select).value
        if mode in ("resume", "retry"):
            return
        policy = self.query_one("#failure-policy", Select).value
        button = self.query_one("#reasons", Button)
        button.display = mode == "download" and policy == "reasons"
        button.disabled = True
        message = "Toda la biblioteca" if mode == "review" else "Selecciona una lista JSON"
        if value:
            try:
                file = Path(value).expanduser()
                if mode == "download":
                    output = Path(self.query_one("#folder", Input).value.strip()).expanduser()
                    if self.plan_key != (file, output):
                        self.plan = DownloadPlan.preview(songs_from_json(file), output, self.config)
                        self.plan_key = (file, output)
                    counts = self.plan.counts()
                    button.disabled = not counts
                    button.label = f"Motivos ({len(self.reasons)})"
                    work = self.plan.select(policy, self.reasons)
                    message = (
                        f"{len(self.plan.pairs)} canciones · {sum(counts.values())} fallidas previas"
                        f" · {sum(map(len, work.values()))} en lote"
                    )
                else:
                    songs = songs_from_json(file)
                    message = f"{sum(map(len, songs.values()))} canciones · {len(songs)} artistas"
            except (OSError, ValueError, RuntimeError):
                self.plan = self.plan_key = None
                message = "No se pudo leer la lista JSON"
        self.query_one("#preview", Static).update(message)

    def refresh_mode(self):
        mode = self.query_one("#mode", Select).value
        download = mode in ("download", "resume", "retry")
        self.query_one("#existing-options").display = mode == "download"
        self.query_one("#failure-options").display = mode == "download"
        self.query_one("#review-options").display = mode == "review"
        file = self.query_one("#file", Input)
        file.parent.display = mode not in ("resume", "retry")
        file.placeholder = (
            "Vacío para revisar toda la biblioteca" if mode == "review" else "Lista JSON"
        )
        self.query_one("#preview").display = file.parent.display
        self.query_one("#engine").parent.display = download
        self.query_one("#workers").parent.display = download or mode == "verify"
        fmt = self.query_one("#format", Select)
        fmt.parent.display = download or mode == "verify"
        fmt.disabled = mode == "resume"
        fmt.display = mode != "resume"
        self.query_one("#quality").display = download
        self.query_one("#units").display = download
        self.query_one("#units", Static).update(
            "kbps/p" if mode == "resume" else "p" if fmt.value == "mp4" else "kbps"
        )
        self.query_one("#start", Button).label = {
            "review": "Abrir revisión",
            "download": "Descargar",
            "dry-run": "Simular",
            "verify": "Verificar",
            "resume": "Reanudar",
            "retry": "Reintentar",
        }[mode] + " · Ctrl+Intro"
        self.preview()
        self.query_one("#info").remove_class("error")
        notes = {
            "review": (
                "Revisa alertas, archivos ausentes y descargas fallidas. B cambia el alcance."
                if self.query_one("#review-scope", Select).value == "partial"
                else "Incluye las ya verificadas y las que elegiste. El avance se guarda por lista."
            ),
            "dry-run": "Consulta fuentes y compara candidatos sin descargar archivos.",
            "verify": "Comprueba los archivos en el disco y actualiza su estado.",
            "resume": "Último lote interrumpido de esta carpeta. Se recuperan la cola y el formato. Elige el motor de nuevo.",
            "retry": "Usa la cola de reintentos de esta biblioteca.",
        }
        if mode == "download":
            policy = self.query_one("#failure-policy", Select).value
            self.query_one("#existing-options").display = policy != "only"
            notes["download"] = {
                "retry": "Se comprobará la lista completa y se reintentarán los fallos.",
                "skip": "Se omiten las fallidas anteriores sin borrar sus intentos.",
                "only": "Solo se procesarán las fallidas de la lista JSON elegida.",
                "reasons": "Elige motivos. Las demás canciones de la lista se procesan como siempre.",
            }[policy]
            if self.query_one("#existing", Select).value == "process" and policy != "only":
                notes["download"] += " Se volverán a procesar los archivos existentes."
        self.query_one("#info", Static).update(notes.get(mode, ""))

    def on_button_pressed(self, event):
        if event.button.id == "reasons":
            self.choose_reasons()
        elif event.button.id in ("browse-file", "browse-folder"):
            key = event.button.id.removeprefix("browse-")
            field = self.query_one("#" + key, Input)

            def picked(path):
                if path is not None:
                    field.value = str(path)
                    self.preview()
                field.focus()

            try:
                self.push_screen(Browser(field.value, key == "folder", self.recent), picked)
            except (ValueError, OSError, RuntimeError) as exc:
                self.notify(str(exc), severity="error")
        elif event.button.id == "exit":
            self.exit()
        else:
            self.action_start()

    def choose_reasons(self):
        self.preview()
        if self.plan and self.plan.counts():

            def chosen(result):
                if result is not None:
                    self.reasons = result
                    self.refresh_mode()

            self.push_screen(FailureReasons(self.plan.counts(), self.reasons), chosen)

    def on_input_submitted(self):
        if self.query_one("#mode", Select).value == "review":
            self.action_start()
        else:
            self.query_one("#start").focus()

    def action_start(self):
        if isinstance(self.screen, (Browser, FailureReasons)):
            return
        mode = self.query_one("#mode", Select).value
        policy = self.query_one("#failure-policy", Select).value
        engine = self.query_one("#engine", Select).value
        fields = {
            k: self.query_one("#" + k, Input).value.strip()
            for k in ("file", "folder", "quality", "workers")
        }
        fmt = str(self.query_one("#format", Select).value)
        resume = None
        for key, default in (
            ("quality", self.config.DEFAULT_QUALITY),
            ("workers", str(self.config.DEFAULT_WORKERS)),
        ):
            field = self.query_one("#" + key)
            if not field.display or not field.parent.display:
                fields[key] = str(default)
        try:
            if not fields["folder"]:
                raise ValueError("Indica la carpeta de la biblioteca.")
            if (
                not fields["quality"].isascii()
                or not fields["quality"].isdigit()
                or not 1 <= int(fields["quality"]) <= 8192
            ):
                raise ValueError("La tasa o la altura debe ser un número entre 1 y 8192.")
            if (
                not fields["workers"].isascii()
                or not fields["workers"].isdigit()
                or not 1 <= int(fields["workers"]) <= self.config.MAX_WORKERS
            ):
                raise ValueError(f"Elige entre 1 y {self.config.MAX_WORKERS} trabajadores.")
            output = Path(fields["folder"]).expanduser()
            opts = [
                "--tui",
                "--output=" + str(output),
                "--workers",
                fields["workers"],
                "--quality",
                fields["quality"],
            ]
            if mode == "resume":
                resume, fmt, songs = pending_session(output)
                opts += ["--data", json.dumps(songs)]
            elif mode == "retry":
                opts.append("--retry")
            elif not fields["file"] and mode == "review":
                opts += ["--data", "{}"]
            else:
                file = Path(fields["file"]).expanduser()
                if not file.is_file():
                    raise ValueError("Selecciona un archivo JSON existente.")
                songs = songs_from_json(file)
                if mode == "download":
                    self.plan = DownloadPlan.preview(songs, output, self.config)
                    self.plan_key = (file, output)
                    self.preview()
                    counts = self.plan.counts()
                    if policy in ("only", "reasons") and not counts:
                        raise ValueError("No hay fallos anteriores en esta lista y carpeta.")
                    if policy == "reasons" and not self.reasons.intersection(counts):
                        raise ValueError("Elige al menos un motivo de fallo para reintentar.")
                    if not self.plan.select(policy, self.reasons):
                        raise ValueError(
                            "Ninguna canción coincide. Cambia la opción de fallos previos."
                        )
                opts += ["--file=" + str(file)]
            if mode in ("review", "verify", "dry-run"):
                opts.append("--" + str(mode))
                if mode == "review":
                    opts += ["--review-scope", str(self.query_one("#review-scope", Select).value)]
            else:
                if (
                    mode != "download"
                    or policy == "only"
                    or self.query_one("#existing", Select).value == "skip"
                ):
                    opts.append("--skip-existing")
                if engine != "heuristic":
                    opts.append("--" + str(engine))
            opts += ["--format", fmt]
            args = parse_args(opts)
            args.resume_session = resume
            if mode == "download":
                args.failure_policy = policy
                args.retry_reasons = frozenset(self.reasons)
        except (ValueError, OSError, RuntimeError) as exc:
            self.query_one("#info").add_class("error")
            self.query_one("#info", Static).update(Text(str(exc)))
            return
        try:
            if mode not in ("resume", "retry") and fields["file"]:
                path = Path(fields["file"]).expanduser().resolve()
                self.recent = [path, *(p for p in self.recent if p != path)][:5]
            for key in ("quality", "workers"):
                field = self.query_one("#" + key)
                if not field.display or not field.parent.display:
                    fields[key] = self.fields.get(key, fields[key])
            write_json_atomic(
                self.prefs, dict(fields, format=fmt, recent=list(map(str, self.recent)))
            )
        except OSError:
            pass
        self.exit(args)
