"""Interactive startup without changing the non-interactive CLI's source rules."""

from __future__ import annotations

import json
from pathlib import Path

from rich.text import Text
from textual.app import App, ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.widgets import Button, Input, Select, Static

from ..config import Config
from ..json_io import write_json_atomic
from .arg_parser import parse_args
from .tui_session import History

MODES = [
    ("Revisar biblioteca", "review"),
    ("Simular búsqueda", "dry-run"),
    ("Verificar archivos", "verify"),
    ("Descargar", "download"),
    ("Reanudar pendientes", "resume"),
    ("Reintentar fallidas", "retry"),
]


class Launcher(App):
    TITLE = "YTDL"
    BINDINGS = [("escape", "quit", "Salir"), ("ctrl+enter", "start", "Abrir")]
    CSS = """
    Screen {align:center middle; background:#0b121c;}
    #form {width:82; max-width:98%; height:auto; max-height:100%; background:#101d2b;
           padding:0 2; border:round #54e0c1; border-title-color:#54e0c1;}
    #form > Horizontal {height:3;}
    #form > Horizontal > Static {width:17; padding-top:1; color:#b8cde0;}
    Input, Select {width:1fr;}
    Button {width:1fr;}
    #info {height:auto; min-height:2; color:#54e0c1;}
    """

    def __init__(self):
        super().__init__()
        self.config = Config()
        self.prefs = Path(".ytdl-terminal.json")
        self.fields = {}
        try:
            data = json.loads(self.prefs.read_text(encoding="utf8"))
            if isinstance(data, dict):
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
                        placeholder="Vacío para revisar toda la biblioteca",
                    )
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
                yield Static("Formato / tasa")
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
            with Horizontal():
                yield Static("Trabajadores")
                yield Input(
                    self.fields.get("workers", str(c.DEFAULT_WORKERS)), type="integer", id="workers"
                )
            yield Static(id="info")
            with Horizontal():
                yield Button("Salir · Esc", id="exit")
                yield Button("Abrir · Ctrl+Intro", id="start", variant="success")

    def on_mount(self):
        self.query_one("#form").border_title = " YTDL   /   Nueva sesión "
        self.refresh_mode()

    def on_select_changed(self, event):
        if event.select.id == "mode":
            self.refresh_mode()

    def refresh_mode(self):
        mode = self.query_one("#mode", Select).value
        self.query_one("#file").disabled = mode in ("resume", "retry")
        self.query_one("#engine").disabled = mode not in ("download", "resume", "retry")
        self.query_one("#format").disabled = mode == "resume"
        notes = {
            "review": "Revisa archivos locales sin iniciar búsquedas. Deja la lista vacía para ver todos.",
            "dry-run": "Consulta fuentes y compara candidatos sin descargar archivos.",
            "verify": "Comprueba los archivos en el disco y actualiza su estado.",
            "resume": "Último lote interrumpido de esta carpeta. Se recuperan la cola y el formato. Elige el motor de nuevo.",
            "retry": "Usa la cola de reintentos de esta biblioteca.",
            "download": "Se iniciará la descarga omitiendo archivos existentes registrados.",
        }
        self.query_one("#info", Static).update(notes.get(mode, ""))

    def on_button_pressed(self, event):
        if event.button.id == "exit":
            self.exit()
        else:
            self.action_start()

    def action_start(self):
        mode = self.query_one("#mode", Select).value
        engine = self.query_one("#engine", Select).value
        fields = {
            k: self.query_one("#" + k, Input).value.strip()
            for k in ("file", "folder", "quality", "workers")
        }
        fmt = str(self.query_one("#format", Select).value)
        resume = None
        try:
            if not fields["folder"]:
                raise ValueError("Indica la carpeta de la biblioteca.")
            if not fields["quality"].isdigit() or not 1 <= int(fields["quality"]) <= 8192:
                raise ValueError("La tasa o la altura debe ser un número entre 1 y 8192.")
            if (
                not fields["workers"].isdigit()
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
                if not (output / ".ytdl-history.sqlite3").is_file():
                    raise ValueError("No se encontró historial en esta biblioteca.")
                history = History(output)
                try:
                    pending = history.unfinished()
                finally:
                    history.close()
                if not pending:
                    raise ValueError("No hay sesiones interrumpidas en esta carpeta.")
                resume, fmt, songs = pending
                opts += ["--data", json.dumps(songs)]
            elif mode == "retry":
                opts.append("--retry")
            elif not fields["file"] and mode == "review":
                opts += ["--data", "{}"]
            else:
                file = Path(fields["file"]).expanduser()
                if not file.is_file():
                    raise ValueError("Selecciona un archivo JSON existente.")
                songs = json.loads(file.read_text(encoding="utf8"))
                if not isinstance(songs, dict) or not all(
                    isinstance(v, list) and all(isinstance(s, str) for s in v)
                    for v in songs.values()
                ):
                    raise ValueError("Se espera un objeto con una lista de canciones por artista.")
                opts += ["--file=" + str(file)]
            if mode in ("review", "verify", "dry-run"):
                opts.append("--" + str(mode))
            else:
                opts.append("--skip-existing")
                if engine != "heuristic":
                    opts.append("--" + str(engine))
            opts += ["--format", fmt]
            args = parse_args(opts)
            args.resume_session = resume
        except (ValueError, OSError) as exc:
            self.query_one("#info", Static).update(Text(str(exc)))
            return
        try:
            write_json_atomic(self.prefs, dict(fields, format=fmt))
        except OSError:
            pass
        self.exit(args)
