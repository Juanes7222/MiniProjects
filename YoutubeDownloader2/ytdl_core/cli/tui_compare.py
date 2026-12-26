"""Side-by-side comparison, preview and deliberate one-recording replacement."""

from __future__ import annotations

import asyncio
import copy
import json
import re
import threading
import time
import uuid
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from rich.cells import chop_cells
from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, DataTable, Input, Static

from ..adaptive import EDITIONS, reason_text
from ..matching import media_id, platform
from ..utils import format_duration, normalize_title
from .manual import (
    candidate_url,
    compare_clips,
    file_version,
    install_choice,
    local_choice,
    more_candidates,
    stream_clip,
)
from .review import _play_clip, _stop_player, clip_length, clip_start_failed
from .review_status import manually_confirmed, prior_choice
from .tui_detail import SIGNALS
from .tui_events import plain


@dataclass(frozen=True)
class ReviewDownload:
    """The exact selection and original file snapshot at confirmation time."""

    pair: tuple[str, str]
    row: dict
    old: dict
    version: tuple | None
    candidates: list[dict]
    token: str
    fmt: str
    quality: str
    origin: str
    partial: bool
    installed: bool = False

    @staticmethod
    def fingerprint(entry):
        return sha256(json.dumps(entry, sort_keys=True).encode()).hexdigest()

    def payload(self):
        # Save public candidate metadata only. Rebuild source URLs from the ID
        # and read credentials, cookies and network settings from the next session.
        fields = (
            "id source public_track title channel channel_id duration album year score breakdown "
            "required_recording language_required provider dimensions verdict gates acceptance training"
        ).split()
        row = {k: self.row[k] for k in fields if k in self.row}
        row["source"] = platform(self.row)
        data = dict(
            row=row,
            original=self.fingerprint(self.old),
            version=self.version,
            fmt=self.fmt,
            quality=self.quality,
            origin=self.origin,
            partial=self.partial,
        )
        return re.sub(
            r'(?i)https?://[^"\s\\]+', "[enlace]", json.dumps(data, default=str, ensure_ascii=False)
        )

    @classmethod
    def restore(cls, token, pair, payload, entry, config):
        data = json.loads(payload)
        row = data["row"]
        candidate_url(row)
        fmt, quality = data["fmt"], data["quality"]
        if (
            fmt not in config.SUPPORTED_FORMATS
            or not re.fullmatch(r"[0-9]+", quality)
            or not 1 <= int(quality) <= 8192
            or not re.fullmatch(r"review:[0-9a-f]{64}", data["origin"])
            or not isinstance(data["partial"], bool)
        ):
            raise ValueError("Los datos de la elección no son válidos.")
        version = tuple(data["version"]) if data["version"] else None
        installed = entry.get("review_download_id") == token
        if installed:
            path = Path(entry.get("file_path") or "")
            if (
                not path.is_file()
                or not entry.get("human_verified")
                or identity(row) != (platform(entry), media_id(entry))
            ):
                raise ValueError("La ficha cambió.")
        elif (
            cls.fingerprint(entry) != data["original"]
            or file_version(Path(entry["file_path"]) if entry.get("file_path") else None) != version
        ):
            raise ValueError("La ficha o el archivo cambió.")
        return cls(
            pair,
            row,
            entry,
            version,
            [row],
            token,
            fmt,
            quality,
            data["origin"],
            data["partial"],
            installed,
        )

    def install(self, args, config, stop):
        opts = copy.copy(args)
        opts.format, opts.quality = self.fmt, self.quality
        opts.review_download_id = self.token
        opts.review_stop = stop
        return install_choice(opts, config, self.pair, self.row, self.old, self.version)


def identity(row):
    return platform(row), row.get("id")


def decisions(row):
    out = Text()
    dims = row.get("dimensions") or {}
    prompts = row.get("prompts") or {}
    if not dims:
        return Text("Sin respuestas del modelo para este candidato.", style="dim")
    for key in dict.fromkeys([*prompts, *(k.split(".")[0] for k in dims)]):
        out.append(plain(prompts.get(key) or SIGNALS.get(key, key)) + "\n", "bold")
        answers = [
            (k.partition(".")[2] or "sí", v) for k, v in dims.items() if k.split(".")[0] == key
        ]
        for n, (name, value) in enumerate(sorted(answers, key=lambda x: -x[1])):
            out.append(f"  {plain(name)}  {value:.1%}\n", "bold" if n == 0 else "dim")
        out.append("\n")
    comparison = row.get("comparison")
    if comparison:
        out.append("Comparación de finalistas\n", "bold")
        if comparison.get("votes"):
            out.append("Posición original del modelo  " + plain(row.get("finalist") or "—") + "\n")
            out.append("Votos  " + plain(", ".join(comparison["votes"])) + "\n")
        out.append("Resultado  " + plain(reason_text(comparison.get("result") or "")) + "\n")
    return out


def attributes(row):
    return {
        "Título": row.get("title"),
        "Artista": row.get("artist"),
        "Idioma": row.get("language"),
        "Edición": " · ".join(EDITIONS.get(k, k) for k in row.get("editions") or []),
        "Duración": format_duration(row["duration"]) if row.get("duration") else None,
        "Canal": row.get("channel"),
        "Álbum": row.get("album"),
        "Año": row.get("year"),
        "Fuente": row.get("source"),
        "ID": row.get("id"),
    }


def card(row, explain, accent, other=None, request=None, width=44):
    out = Text()
    if not row:
        return Text("Pulsa S para buscar más versiones.", style="dim")

    def field(name, value):
        out.append(name.ljust(13), "dim")
        out.append(plain(value if value is not None and value != "" else "—") + "\n")

    if explain:
        field("Motor", row.get("provider"))
        out.append(decisions(row))
        return out

    # Reserve the same number of lines for each value on both sides.
    def wrap(item):
        return chop_cells(plain(item or "—"), max(8, width - 11))

    opposite = attributes(other or {})
    for name, value in attributes(row).items():
        peer = opposite[name]
        if not (value or peer):
            continue
        differs = other and value != peer
        out.append(
            ("≠ " if differs else "  ") + name.ljust(9), "bold " + accent if differs else "dim"
        )
        lines = wrap(value)
        lines += [""] * max(0, len(wrap(peer)) - len(lines))
        out.append(("\n" + " " * 11).join(lines) + "\n", "bold" if differs else "")
    if request and row.get("title"):
        exact = normalize_title(row["title"]) == normalize_title(request[1])
        out.append(
            "✓ Título solicitado\n" if exact else "≠ Título diferente\n",
            accent if exact else "yellow",
        )
    alerts = [*(row.get("gates") or []), row.get("review")]
    if row.get("edition_risk"):
        alerts.append("Edición dudosa")
    if row.get("language_hint"):
        alerts.append("Posible traducción")
    for alert in dict.fromkeys(filter(None, alerts)):
        out.append("! " + plain(reason_text(alert)) + "\n", "bold yellow")
    rejected = (row.get("score") or 0) <= -9999
    if any(row.get(k) is not None for k in ("score", "provider", "verdict", "acceptance")):
        out.append("\nEVALUACIÓN\n", "bold " + accent)
        if row.get("score") is not None:
            field("Heurística", "Descartada" if rejected else row["score"])
        field("Motor", row.get("provider") or "Heurística")
        if row.get("verdict") is not None:
            field("Puntuación", f"{row['verdict']:.3f}")
        if row.get("acceptance") is not None:
            field("Aceptación", f"{row['acceptance']:.1%}")
    if row.get("breakdown") and not rejected:
        out.append("\nSEÑALES\n", "bold " + accent)
        for key, value in row["breakdown"].items():
            out.append(plain(SIGNALS.get(key, key.replace("_", " "))) + "  ", "dim")
            out.append(plain(value) + "\n")
    return out


class Compare(ModalScreen[dict]):
    BINDINGS = [
        ("escape", "back", "Volver"),
        ("q", "back", "Volver"),
        ("left_square_bracket", "cycle(0,-1)", "Anterior A"),
        ("right_square_bracket", "cycle(0,1)", "Siguiente A"),
        ("left", "cycle(1,-1)", "Anterior B"),
        ("right", "cycle(1,1)", "Siguiente B"),
        ("a", "choose(0)", "Elegir A"),
        ("b", "choose(1)", "Elegir B"),
        ("1", "hear(0)", "Oír A"),
        ("2", "hear(1)", "Oír B"),
        ("space", "silence", "Detener"),
        ("n", "neither", "Ninguno"),
        ("s", "search", "Buscar"),
        ("d", "decisions", "Modelo"),
        ("h", "fingerprints", "Huellas"),
        ("r", "install", "Confirmar"),
        ("enter", "install", "Confirmar"),
        ("ctrl+d", "direct", "Descargar selección"),
        ("f", "pin", "Fijar A"),
    ]
    DEFAULT_CSS = """
    Compare {background:$background; padding:1 1;}
    Compare #request {height:2; padding:0 1;}
    Compare #comparison {height:1fr;}
    Compare #picklist {height:30%; min-height:3; max-height:10; margin-bottom:1;}
    Compare.short #picklist {height:5; margin-bottom:0;}
    Compare .recording {width:1fr; height:1fr; background:$surface; border:round $primary; padding:0 1;}
    Compare .chosen {border:round $accent; border-title-color:$accent; border-title-style:bold;}
    Compare #notice {height:2; padding:0 1; color:$accent;}
    Compare Horizontal.controls Button {padding:0; text-wrap:nowrap;}
    Compare Horizontal.controls {height:1; margin-top:1;}
    Compare Input {display:none;}
    Compare.short {padding:0 1;}
    Compare.short Horizontal.controls {margin-top:0;}
    """

    def __init__(
        self,
        args,
        config,
        pair,
        old,
        choices,
        initial=0,
        readonly=False,
        *,
        enqueue=None,
        failure=False,
        select=False,
        manual_choices=None,
        background=None,
    ):
        super().__init__()
        self.args, self.config, self.pair, self.old = args, config, pair, old
        self.manual_choices = manual_choices or {}
        self.background = background
        self.path = Path(old["file_path"]) if old.get("file_path") else None
        self.version = file_version(self.path)
        self.rows = []
        if self.version:
            self.rows.append(local_choice(old))
        self.merge(choices)
        # The inspector indexes the original results, before merge removes duplicates.
        i = 0
        if not self.version and 0 <= initial < len(choices):
            target = identity(choices[initial])
            i = next((j for j, row in enumerate(self.rows) if identity(row) == target), -1)
            if i < 0:
                i, select = 0, False
        self.indices = [i, (i + 1) % max(1, len(self.rows)) if len(self.rows) > 1 else -1]
        self.pinned = False
        self.play_start = 0.0
        self.play_seconds = 0.0
        self.retried = False
        self.chosen = None
        self.readonly = readonly or args.dry_run or args.verify
        self.enqueue = enqueue
        self.failure = failure
        self.direct = failure and not self.readonly and self.version is None
        self.preselect = select and self.direct and 0 <= initial < len(choices)
        self.busy = self.explain = False
        self.cancel = threading.Event()
        self.player = None
        self.listen_side = None
        self.lock = threading.Lock()

    def merge(self, choices):
        existing = {identity(row): row for row in self.rows if row.get("id")}
        for row in choices:
            if not row.get("id"):
                continue
            code = identity(row)
            if code not in existing:
                self.rows.append(row)
                existing[code] = row
            else:
                current = existing[code]
                for k, v in row.items():
                    if current.get(k) is None:
                        current[k] = v

    def compose(self) -> ComposeResult:
        yield Static(Text(plain(self.pair[1]) + "\n" + plain(self.pair[0]), "bold"), id="request")
        yield DataTable(id="picklist", cursor_type="row", zebra_stripes=True)
        with Horizontal(id="comparison"):
            for side in ("A", "B"):
                with VerticalScroll(id="pane" + side, classes="recording"):
                    yield Static(id="card" + side)
        yield Static(id="notice")
        yield Input(
            id="query",
            placeholder="Consulta de YouTube o Intro para ampliar la búsqueda automática",
        )
        with Horizontal(classes="controls"):
            for key, name in (
                ("nextA", "[ ] Cambiar A"),
                ("hearA", "1 Oír A"),
                ("pickA", "A Elegir"),
                ("nextB", "← → Cambiar B"),
                ("hearB", "2 Oír B"),
                ("pickB", "B Elegir"),
            ):
                yield Button(Text(name), id=key)
        with Horizontal(classes="controls"):
            for key, name in (
                ("searchMore", "S Buscar"),
                ("model", "D Modelo"),
                ("fingerprints", "H Huellas"),
                ("pin", "F Fijar A"),
                ("install", "R Confirmar"),
                ("back", "Esc Volver"),
            ):
                yield Button(name, id=key)

    def on_mount(self):
        self.query_one("#install").disabled = self.readonly
        self.query_one("#picklist").display = self.failure
        if self.failure:
            self.fill_list()
        self.refresh_cards()
        self.show_actions()
        if self.preselect:
            self.call_after_refresh(self.action_choose, 0)
        elif not self.rows or (not self.failure and len(self.rows) < 2):
            self.action_search()
        self.set_interval(0.4, self.poll_audio)

    def enable_download(self, choices, enqueue):
        if not self.readonly or self.args.dry_run or self.args.verify or self.version:
            return
        self.enqueue = enqueue
        self.readonly = False
        self.failure = self.direct = True
        self.merge(choices)
        if self.indices[1] < 0 and len(self.rows) > 1:
            self.indices[1] = 1
        install = self.query_one("#install", Button)
        install.disabled = False
        install.label = "R Confirmar"
        query = self.query_one("#query", Input)
        self.fill_list()
        self.refresh_cards()
        if not self.busy and not query.display:
            self.show_actions()

    def show_actions(self):
        if self.readonly:
            if self.args.dry_run or self.args.verify:
                self.message("Solo consulta · la simulación y la verificación no descargan audio")
            else:
                self.message("Solo consulta · la canción sigue en proceso o ya tiene una grabación")
        elif self.direct:
            prefix = "El lote continúa · " if self.enqueue else ""
            self.message(
                prefix + "A/B elegir · Intro seleccionar · R confirmar · Ctrl+D descarga directa"
            )
        else:
            self.message("A/B elegir · R o Intro confirmar · F fijar A · Espacio detener")

    def fill_list(self, *, focus=True):
        table = self.query_one("#picklist", DataTable)
        table.display = bool(self.rows)
        table.clear(columns=True)
        compact = self.size.width < 110
        table.add_column("#", width=3)
        table.add_column("Grabación", width=max(14, self.size.width - (41 if compact else 68)))
        table.add_column("Canal", width=17 if compact else 24)
        table.add_column("Duración", width=8)
        if not compact:
            table.add_columns("Fuente", "Puntos")
        for i, row in enumerate(self.rows):
            table.add_row(
                str(i + 1),
                Text(plain(row.get("title") or "—")[:55]),
                Text(plain(row.get("artist") or row.get("channel") or "—")[:32]),
                format_duration(row["duration"]) if row.get("duration") else "—",
                *(
                    []
                    if compact
                    else [Text(plain(row.get("source") or "—")), str(row.get("score") or 0)]
                ),
            )
        if self.rows:
            table.move_cursor(row=self.indices[int(self.pinned)], animate=False)
            if focus and not self.query_one("#query", Input).display:
                table.focus()

    def on_data_table_row_highlighted(self, event):
        event.stop()
        if self.busy or event.cursor_row != event.data_table.cursor_row:
            return
        i = event.cursor_row
        side = int(self.pinned)
        if i == self.indices[side] or not 0 <= i < len(self.rows):
            return
        self.stop_audio()
        self.chosen = None
        if self.indices[1 - side] == i:
            if self.pinned:
                self.action_cycle(1, 1 if i > self.indices[1] else -1)
                return
            self.indices[1] = self.indices[0]
        self.indices[side] = i
        self.refresh_cards()
        self.show_actions()

    def on_data_table_row_selected(self, event):
        event.stop()
        if not self.busy and event.cursor_row == self.indices[int(self.pinned)]:
            if self.chosen is None:
                self.action_choose(int(self.pinned))
            else:
                self.action_install()

    def on_resize(self, event):
        self.set_class(event.size.height < 30, "short")
        if self.failure and self.rows:
            self.fill_list(focus=False)
        self.refresh_cards()
        for side, keys in (("A", "[ ]"), ("B", "← →")):
            name = "Cambiar" if event.size.width >= 94 else "Otra"
            self.query_one("#next" + side, Button).label = Text(f"{keys} {name} {side}")

    def option(self, side):
        i = self.indices[side]
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def message(self, text):
        self.query_one("#notice", Static).update(Text(plain(text)))

    def previously_chosen(self, row):
        if row.get("local"):
            row = self.old
            if manually_confirmed(row):
                return True
        return prior_choice(row, self.pair, self.config.SELECTION_RULES, self.manual_choices)

    def refresh_cards(self):
        accent = self.app.current_theme.accent or "cyan"
        for i, side in enumerate("AB"):
            row = self.option(i)
            pane = self.query_one("#pane" + side, VerticalScroll)
            pane.set_class(self.chosen == i, "chosen")
            pane.border_title = side + (
                "   ·   Archivo local"
                if row and row.get("local")
                else f"   ·   {self.indices[i] + 1}/{len(self.rows)}"
                if row
                else "   ·   Sin candidato"
            )
            pane.border_subtitle = (
                "Selección"
                if self.chosen == i
                else "Tu elección anterior"
                if row and self.previously_chosen(row)
                else ""
            )
            self.query_one("#card" + side, Static).update(
                card(
                    row,
                    self.explain,
                    accent,
                    self.option(1 - i),
                    self.pair,
                    self.size.width // 2 - 7,
                )
            )
            pane.scroll_home(animate=False)
            self.query_one("#pick" + side).disabled = not row or self.readonly
            self.query_one("#hear" + side).disabled = not row
        self.query_one("#pin", Button).disabled = len(self.rows) < 2
        self.query_one("#model", Button).label = "D Ficha" if self.explain else "D Modelo"

    def action_pin(self):
        if self.busy or len(self.rows) < 2:
            return
        self.pinned = not self.pinned
        self.query_one("#pin", Button).label = "F Soltar A" if self.pinned else "F Fijar A"
        if self.failure:
            self.fill_list()
        self.message("A fija · ↑ ↓ o ← → cambian B" if self.pinned else "A libre · [ ] cambian A")

    def action_cycle(self, side, step):
        if self.pinned and (side == 0 or len(self.rows) == 2):
            if self.failure:
                self.query_one("#picklist", DataTable).move_cursor(
                    row=self.indices[1], animate=False
                )
            self.message("A fija · F para soltarla")
            return
        if self.busy or len(self.rows) < 2:
            return
        self.stop_audio()
        self.chosen = None
        i = (self.indices[side] + step) % len(self.rows)
        if i == self.indices[1 - side]:
            if len(self.rows) == 2:
                self.indices.reverse()
            else:
                self.indices[side] = (i + step) % len(self.rows)
        else:
            self.indices[side] = i
        self.refresh_cards()
        if self.failure:
            self.query_one("#picklist", DataTable).move_cursor(
                row=self.indices[int(self.pinned)], animate=False
            )
        self.show_actions()

    def action_fingerprints(self):
        if self.busy:
            return
        rows = [self.option(0), self.option(1)]
        if not all(rows):
            self.message("Se necesitan dos grabaciones para comparar.")
            return
        self.stop_audio()
        self.busy = True
        self.message("Comparando los fragmentos A y B con Chromaprint…")
        self.run_worker(self.match_audio(rows))

    async def match_audio(self, rows):
        from ..audio_match import describe

        try:
            result = await asyncio.to_thread(compare_clips, rows, self.path, self.args, self.config)
            self.message(describe(result))
        except ValueError as error:
            self.message(str(error))
        except Exception:
            self.message("No se pudo analizar el audio de ambas grabaciones.")
        finally:
            self.busy = False

    def action_decisions(self):
        self.explain = not self.explain
        self.refresh_cards()

    def action_choose(self, side):
        if not self.busy and self.option(side):
            if self.readonly:
                self.show_actions()
                return
            self.chosen = side
            self.refresh_cards()
            if self.direct:
                self.message(
                    f"Elegiste {'AB'[side]} · R o Intro confirmar descarga · Ctrl+D descarga directa"
                )
            elif self.option(side).get("local"):
                self.message("R para confirmar el archivo local sin descargarlo de nuevo")
            else:
                self.message(f"Elegiste {'AB'[side]} · R para revisar y confirmar")

    def action_search(self):
        if not self.busy:
            field = self.query_one(Input)
            field.display = True
            field.focus()
            self.message("Intro busca nuevas versiones. Esc cierra la búsqueda.")

    def on_input_submitted(self, event):
        event.stop()
        if self.busy:
            return
        self.hide_input()
        self.stop_audio()
        self.busy = True
        self.message("Buscando alternativas…")
        self.run_worker(self.find_more(event.value))

    def on_input_changed(self, event):
        event.stop()

    def hide_input(self):
        self.query_one(Input).display = False
        self.query_one("#picklist" if self.failure and self.rows else "#paneA").focus()

    async def find_more(self, query):
        try:
            items = await asyncio.to_thread(
                more_candidates, self.pair, self.args, self.config, query
            )
            n = len(self.rows)
            self.merge(items)
            if self.rows and len(self.rows) > n:
                self.chosen = None
                if self.pinned:
                    self.indices[1] = n
                elif self.failure:
                    self.indices = [n, 0 if n else 1 if len(self.rows) > 1 else -1]
                else:
                    self.indices[1] = max(1, n) if len(self.rows) > 1 else -1
            if self.failure:
                self.fill_list()
            self.refresh_cards()
            self.message(
                f"{len(self.rows) - n} alternativas nuevas · {len(self.rows)} en total · S Buscar más"
            )
        except Exception as error:
            self.message(f"No se pudo completar la búsqueda · {type(error).__name__}")
        finally:
            self.busy = False

    def stop_audio(self):
        with self.lock:
            self.cancel.set()
            player, self.player = self.player, None
            self.listen_side = None
        _stop_player(player)

    def poll_audio(self):
        player, side = self.player, self.listen_side
        if player is None or side is None:
            return
        elapsed = time.monotonic() - self.play_start
        code = player.poll()
        if code is not None:
            # ffplay can return 0 without playing anything. A quick switch must
            # not look like a completed clip or require a second keypress.
            early = clip_start_failed(elapsed, self.play_seconds)
            retry = early and not self.retried
            self.stop_audio()
            if retry:
                self.start_audio(side, retry=True)
            elif early or code != 0:
                self.message(f"No se pudo reproducir {'AB'[side]} · Comprueba la fuente y ffplay")
            else:
                self.message("Fragmento terminado")
        elif not self.query_one("#query", Input).display:
            remaining = max(0, int(self.play_seconds) - int(elapsed))
            self.message(
                f"♫ {'AB'[side]} · fragmento al 30% · ~{remaining} s restantes · Espacio detener"
            )

    def action_silence(self):
        self.stop_audio()
        if not self.busy:
            self.message("Audio detenido")

    def action_hear(self, side):
        if not self.option(side) or self.busy:
            return
        if self.listen_side == side and (self.player is None or self.player.poll() is None):
            self.action_silence()
            return
        self.stop_audio()
        self.start_audio(side)

    def start_audio(self, side, *, retry=False):
        row = self.option(side)
        seconds = self.args.review_clip_seconds
        if not row.get("local"):
            seconds = min(90, seconds)
        self.play_seconds = clip_length(seconds, row.get("duration"))
        self.retried = retry
        self.cancel = threading.Event()
        self.listen_side = side
        action = "Reintentando" if retry else "Preparando"
        self.message(f"{action} audio {'AB'[side]}…")
        self.run_worker(self.hear(row, self.cancel, side, retry))

    async def hear(self, row, cancel, side, retry):
        def play():
            if cancel.is_set():
                return
            player = (
                _play_clip(self.path.resolve(), self.args.review_clip_seconds)
                if row.get("local")
                else stream_clip(row, self.args, cancel)
            )
            with self.lock:
                if not cancel.is_set() and cancel is self.cancel:
                    self.play_start = time.monotonic()
                    self.player = player
                    return
            # A superseded request can finish opening after a new one has
            # started. Never wait for that old process while holding the lock.
            _stop_player(player)

        try:
            if retry:
                # Let the audio device settle after the previous player closed.
                await asyncio.sleep(0.2)
                if cancel.is_set():
                    return
            await asyncio.to_thread(play)
            if not cancel.is_set() and cancel is self.cancel:
                if self.player is None:
                    raise ValueError("Archivo no reproducible")
                self.poll_audio()
        except Exception as error:
            if not cancel.is_set() and cancel is self.cancel:
                self.stop_audio()
                self.message(
                    f"No se pudo reproducir · {type(error).__name__}. Comprueba la fuente y ffplay."
                )

    def action_direct(self):
        if self.direct and not self.query_one(Input).display:
            if self.chosen is None:
                self.chosen = int(self.pinned)
            self.action_install(direct=True)

    def action_install(self, *, direct=False):
        from .tui import Dialog

        if self.readonly:
            self.show_actions()
            return
        if self.busy:
            return
        if self.chosen is None:
            self.message("Selecciona primero A o B")
            return
        row = self.option(self.chosen)
        self.stop_audio()
        local = row.get("local")
        operation = (
            "Confirmar archivo local"
            if local
            else "Reemplazar con copia de seguridad"
            if self.version
            else "Descargar selección"
        )
        warning = "Se guardará tu aprobación para esta canción."
        if not local:
            try:
                candidate_url(row)
            except ValueError as exc:
                self.message(str(exc))
                return
        if not local and platform(row) == "youtube":
            warning += " Se fijará este ID de YouTube para futuras búsquedas."
        if self.background and not local:
            warning += " Se descargará en segundo plano y pasarás a la siguiente canción."
        elif self.enqueue:
            warning += " La descarga se hará en segundo plano sin reemplazar archivos."
        if row.get("gates") or row.get("review"):
            warning += " Hay advertencias de selección. Comprueba el intérprete y la edición."

        def confirm(ok):
            if ok:
                if self.background and not local:
                    job = ReviewDownload(
                        self.pair,
                        dict(row),
                        self.old,
                        self.version,
                        [dict(item) for item in self.rows if not item.get("local")],
                        uuid.uuid4().hex,
                        self.args.format,
                        str(self.args.quality),
                        self.background.key,
                        self.pair in self.background.partial,
                    )
                    try:
                        self.background.history.reserve_change(job, job.payload())
                    except ValueError as exc:
                        self.message(str(exc))
                        return
                    self.busy = True
                    self.dismiss(dict(mode="En cola", rows=self.rows, download=job))
                    return
                if self.enqueue:
                    try:
                        if self.enqueue(row, self.rows):
                            self.busy = True
                            self.dismiss(dict(mode="En cola", rows=self.rows))
                            return
                    except ValueError as exc:
                        self.message(str(exc))
                        return
                self.busy = True
                self.message("Verificando y guardando la selección…")
                self.run_worker(self.commit(row))

        if direct and self.direct and not local:
            confirm(True)
            return
        self.app.push_screen(
            Dialog(
                f"{operation}\n{plain(self.pair[0])} · {plain(self.pair[1])}\n\n{plain(row.get('title'))}\n{plain(row.get('channel') or '')} · {plain(row.get('id'))}\n\n{warning}",
                "Confirmar",
            ),
            confirm,
        )

    async def commit(self, row):
        from .tui_session import feedback

        try:
            if row.get("local"):
                cand = dict(
                    key="::".join(self.pair),
                    artist=self.pair[0],
                    song=self.pair[1],
                    entry=self.old,
                    path=self.path,
                    version=self.version[2:],
                )
                await asyncio.to_thread(feedback, self.args, self.config, cand, True)
                outcome = dict(mode="Aceptación", backup=None, warnings=[])
            else:
                if self.enqueue:
                    # The last automatic job can finish while the user is
                    # reading the dialog. The batch writer must be closed first.
                    from ..state import load_state

                    while self.app.running:
                        await asyncio.sleep(0.1)
                    state = await asyncio.to_thread(
                        load_state, self.args.output, self.config.STATE_FILE
                    )
                    self.old = state["downloads"].get("::".join(self.pair), {})
                    if self.old.get("file_path"):
                        raise ValueError("Ya existe una grabación. Se conservó el archivo.")
                entry, backup, warnings = await asyncio.to_thread(
                    install_choice, self.args, self.config, self.pair, row, self.old, self.version
                )
                outcome = dict(
                    mode="Reemplazo" if backup else "Selección", backup=backup, warnings=warnings
                )
        except (ValueError, OSError) as error:
            self.message(f"No se guardó la selección · {error}")
        except Exception as error:
            self.message(f"No se guardó la selección · {type(error).__name__}")
        else:
            self.dismiss(dict(outcome, rows=self.rows))
        finally:
            self.busy = False

    def action_neither(self):
        if not self.busy:
            self.stop_audio()
            self.dismiss(dict(mode="Ninguno", rows=self.rows))

    def action_back(self):
        if self.query_one(Input).display:
            self.hide_input()
            self.message("Busca con S o vuelve con Esc")
        elif not self.busy:
            self.stop_audio()
            self.dismiss(dict(mode="", rows=self.rows))
        else:
            self.message("Espera a que termine la operación")

    def on_unmount(self):
        self.stop_audio()

    def on_button_pressed(self, event):
        event.stop()
        key = event.button.id
        actions = {
            "back": self.action_back,
            "searchMore": self.action_search,
            "pin": self.action_pin,
            "model": self.action_decisions,
            "fingerprints": self.action_fingerprints,
            "install": self.action_install,
        }
        if key in actions:
            actions[key]()
        elif key.startswith("next"):
            self.action_cycle("AB".index(key[-1]), 1)
        elif key.startswith("pick"):
            self.action_choose("AB".index(key[-1]))
        elif key.startswith("hear"):
            self.action_hear("AB".index(key[-1]))
