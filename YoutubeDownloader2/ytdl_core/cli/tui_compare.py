"""Side-by-side comparison, preview and deliberate one-recording replacement."""

from __future__ import annotations

import asyncio
import threading
from pathlib import Path

from rich.text import Text
from textual.app import ComposeResult
from textual.containers import Horizontal, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Button, Input, Static

from ..adaptive import EDITIONS, reason_text
from ..matching import platform
from ..utils import format_duration
from .manual import (
    compare_clips,
    file_version,
    install_choice,
    local_choice,
    more_candidates,
    stream_clip,
)
from .review import _play_clip, _stop_player
from .tui_detail import SIGNALS
from .tui_events import plain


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


def card(row, explain, accent):
    out = Text()
    if not row:
        return Text("Pulsa S para buscar más versiones.", style="dim")
    out.append(plain(row.get("title") or "Título sin registrar") + "\n", "bold")

    def field(name, value):
        out.append(name.ljust(13), "dim")
        out.append(plain(value if value is not None and value != "" else "—") + "\n")

    if explain:
        field("Motor", row.get("provider"))
        out.append("\n")
        out.append(decisions(row))
        return out
    out.append("\n")
    field("Artista", row.get("artist"))
    field("Canal", row.get("channel"))
    field("Álbum", row.get("album"))
    if row.get("editions"):
        field("Edición", " · ".join(EDITIONS.get(k, k) for k in row["editions"]))
    field("Año", row.get("year"))
    field("Idioma", row.get("language"))
    field("Duración", format_duration(row["duration"]) if row.get("duration") else None)
    field("Fuente", row.get("source"))
    field("ID", row.get("id"))
    out.append("\nEVALUACIÓN\n", "bold " + accent)
    rejected = (row.get("score") or 0) <= -9999
    field("Heurística", "Descartada" if rejected else row.get("score"))
    field("Motor", row.get("provider") or "Heurística")
    if row.get("verdict") is not None:
        field("Puntuación", f"{row['verdict']:.3f}")
    if row.get("acceptance") is not None:
        field("Aceptación", f"{row['acceptance']:.1%}")
    alerts = [*(row.get("gates") or []), row.get("review")]
    if row.get("edition_risk"):
        alerts.append("Edición dudosa")
    if row.get("language_hint"):
        alerts.append("Posible traducción")
    for alert in dict.fromkeys(filter(None, alerts)):
        out.append("! " + plain(reason_text(alert)) + "\n", "bold yellow")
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
        ("r", "install", "Guardar"),
    ]
    DEFAULT_CSS = """
    Compare {background:$background; padding:1 1;}
    Compare #request {height:2; padding:0 1;}
    Compare #comparison {height:1fr;}
    Compare .recording {width:1fr; height:1fr; background:$surface; border:round $primary; padding:0 1;}
    Compare .chosen {border:round $accent; border-title-color:$accent; border-title-style:bold;}
    Compare #notice {height:2; padding:0 1; color:$accent;}
    Compare Horizontal.controls {height:1; margin-top:1;}
    Compare Input {display:none;}
    Compare.short {padding:0 1;}
    Compare.short Horizontal.controls {margin-top:0;}
    """

    def __init__(self, args, config, pair, old, choices, initial=0, readonly=False):
        super().__init__()
        self.args, self.config, self.pair, self.old = args, config, pair, old
        self.path = Path(old["file_path"]) if old.get("file_path") else None
        self.version = file_version(self.path)
        self.rows = []
        if self.version:
            self.rows.append(local_choice(old))
        self.merge(choices)
        i = min(initial, max(0, len(self.rows) - 1)) if not self.version else 0
        self.indices = [i, (i + 1) % max(1, len(self.rows)) if len(self.rows) > 1 else -1]
        self.chosen = None
        self.readonly = readonly or args.dry_run or args.verify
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
                ("neither", "N Ninguno"),
                ("install", "R Guardar"),
                ("back", "Esc Volver"),
            ):
                yield Button(name, id=key)

    def on_mount(self):
        self.query_one("#install").disabled = self.readonly
        self.refresh_cards()
        self.message(
            "Solo consulta · abre Revisión para guardar"
            if self.readonly
            else "Elige A o B y pulsa R para confirmar. Espacio detiene el audio."
        )
        if len(self.rows) < 2:
            self.action_search()
        self.set_interval(0.4, self.poll_audio)

    def on_resize(self, event):
        self.set_class(event.size.height < 30, "short")

    def option(self, side):
        i = self.indices[side]
        return self.rows[i] if 0 <= i < len(self.rows) else None

    def message(self, text):
        self.query_one("#notice", Static).update(Text(plain(text)))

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
            pane.border_subtitle = "Selección" if self.chosen == i else ""
            self.query_one("#card" + side, Static).update(card(row, self.explain, accent))
            pane.scroll_home(animate=False)
            self.query_one("#pick" + side).disabled = not row
            self.query_one("#hear" + side).disabled = not row
        self.query_one("#model", Button).label = "D Ficha" if self.explain else "D Modelo"

    def action_cycle(self, side, step):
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
        self.message("Cambio de candidato · elige de nuevo con A o B")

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
            self.chosen = side
            self.refresh_cards()
            if self.readonly:
                self.message("Solo consulta · abre Revisión para guardar")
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
        self.query_one("#paneA").focus()

    async def find_more(self, query):
        try:
            items = await asyncio.to_thread(
                more_candidates, self.pair, self.args, self.config, query
            )
            n = len(self.rows)
            self.merge(items)
            if self.rows and len(self.rows) > n:
                self.chosen = None
                self.indices[1] = max(1, n) if len(self.rows) > 1 else -1
            self.refresh_cards()
            self.message(f"{len(self.rows) - n} alternativas nuevas · {len(self.rows)} en total")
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
        if self.player and self.player.poll() is not None:
            failed = self.player.returncode != 0
            self.stop_audio()
            self.message("Error al reproducir el audio" if failed else "Fragmento terminado")

    def action_silence(self):
        self.stop_audio()
        if not self.busy:
            self.message("Audio detenido")

    def action_hear(self, side):
        row = self.option(side)
        if not row or self.busy:
            return
        same = self.listen_side == side
        self.action_silence()
        if same:
            return
        self.cancel = threading.Event()
        self.listen_side = side
        self.message(f"Preparando audio {'AB'[side]}…")
        self.run_worker(self.hear(row, self.cancel, side))

    async def hear(self, row, cancel, side):
        def play():
            player = (
                _play_clip(self.path.resolve(), self.args.review_clip_seconds)
                if row.get("local")
                else stream_clip(row, self.args, cancel)
            )
            with self.lock:
                if cancel.is_set():
                    _stop_player(player)
                else:
                    self.player = player

        try:
            await asyncio.to_thread(play)
            if not cancel.is_set():
                if self.player is None:
                    raise ValueError("Archivo no reproducible")
                self.message(f"♫ Reproduciendo {'AB'[side]} · Espacio para detener")
        except Exception as error:
            if not cancel.is_set():
                self.listen_side = None
                self.message(
                    f"No se pudo reproducir · {type(error).__name__}. Comprueba la fuente y ffplay."
                )

    def action_install(self):
        from .tui import Dialog

        if self.busy or self.readonly:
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
            warning += " Se fijará este ID de YouTube para futuras búsquedas."
        if row.get("gates") or row.get("review"):
            warning += " Hay advertencias de selección. Comprueba el intérprete y la edición."

        def confirm(ok):
            if ok:
                self.busy = True
                self.message("Verificando y guardando la selección…")
                self.run_worker(self.commit(row))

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
            "neither": self.action_neither,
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
