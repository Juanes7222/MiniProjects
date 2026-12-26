"""One command catalogue shared by help, argument expansion and UI selection."""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Command:
    name: str
    operand: str
    switch: str
    description: str
    options: str

    @property
    def dashboard(self):
        return self.name in ("download", "search", "verify", "review", "retry", "resume")

    @property
    def usage(self):
        return f"{self.name} {self.operand}".rstrip()


COMMANDS = (
    Command(
        "download", "LISTA", "", "Descargar canciones", "--skip-existing --workers 8 --decider"
    ),
    Command(
        "search",
        "LISTA",
        "--dry-run",
        "Buscar sin descargar ni iniciar modelos",
        "--sources youtube --max-results 8",
    ),
    Command(
        "verify", "LISTA", "--verify", "Verificar los archivos locales", "--workers 4 --report json"
    ),
    Command(
        "review", "[LISTA]", "--review", "Revisar la biblioteca o una lista", "--active-review"
    ),
    Command("retry", "", "--retry", "Reintentar los fallos guardados", "--skip-existing --kev"),
    Command(
        "resume",
        "",
        "--resume",
        "Reanudar el último lote interrumpido en el panel",
        "--output ./downloads",
    ),
    Command(
        "repair",
        "LISTA",
        "--repair",
        "Verificar y volver a descargar archivos dañados",
        "--report csv",
    ),
    Command(
        "url", "URL", "--url", "Descargar una URL directa o una lista de reproducción", "--limit 5"
    ),
    Command(
        "audit",
        "",
        "--audit-library",
        "Crear selection_audit.json sin conexión",
        "--output ./downloads",
    ),
    Command(
        "performance",
        "",
        "--performance",
        "Consultar el rendimiento histórico",
        "--output ./downloads",
    ),
    Command(
        "compare",
        "AUDIO REFERENCIA",
        "--compare-audio",
        "Comparar dos archivos de audio locales",
        "--no-cache",
    ),
)
BY_NAME = {cmd.name: cmd for cmd in COMMANDS}
SOURCES = (
    "file",
    "data",
    "url",
    "retry",
    "resume",
    "audit_library",
    "compare_audio",
    "performance",
)
MODES = ("dry_run", "review", "verify", "repair")
PROVIDERS = ("kev", "decider", "jev")


def overview():
    lines = [
        "Sin argumentos, ytdl abre el panel de terminal. Elige una operación o usa las opciones clásicas.",
        "",
        "Comandos",
        *(f"  {cmd.usage:<29} {cmd.description}" for cmd in COMMANDS),
        "",
        "Usa ytdl COMANDO --help para ver un ejemplo. LISTA es un archivo JSON.",
        "El panel se abre en sesiones interactivas compatibles. Usa --cli para salida lineal.",
        "En scripts y redirecciones la salida es lineal. --quiet suprime los mensajes habituales.",
    ]
    return "\n".join(lines)


def command_help(cmd):
    example = {
        "LISTA": "song.json",
        "[LISTA]": "song.json",
        "URL": "https://youtu.be/ID",
        "AUDIO REFERENCIA": "pista.mp3 original.flac",
    }.get(cmd.operand, "")
    print(f"ytdl {cmd.usage} [opciones]\n\n{cmd.description}.")
    print("Ejemplo\n  " + " ".join(v for v in ("ytdl", cmd.name, example, cmd.options) if v))
    if "LISTA" in cmd.operand:
        print("También admite --file RUTA, --data JSON o una lista definida en --profile.")
    if cmd.dashboard:
        print(
            "Panel interactivo por defecto. Usa --cli para salida lineal."
            if cmd.name != "resume"
            else "Requiere el panel interactivo. Recupera las canciones y el formato. Vuelve a indicar el modelo."
        )
    else:
        print("Salida lineal.")
    print("\nOpciones frecuentes")
    if cmd.name != "compare":
        print("  --output DIR          Carpeta de la biblioteca")
    if cmd.name in ("download", "resume", "retry"):
        print("  --decider | --kev     Elegir un modelo local")
        print("  --stage-workers N N N N    Búsqueda, verificación, descarga y posproceso")
        print("  --compare-finalists   Comparar dos fragmentos de audio si hay empate")
    if cmd.name in ("download", "repair", "verify", "retry", "resume"):
        print("  --workers N           Concurrencia base")
    if cmd.name in ("download", "repair", "url", "verify", "retry", "resume"):
        print("  --report FORMATO      json, csv o m3u. Se puede repetir")
    if cmd.name in ("download", "search", "retry", "resume", "repair"):
        print("  --sources LISTA       Fuentes separadas por comas")
        print("  --score-threshold N   Puntuación compuesta mínima")
    if cmd.name == "review":
        print("  --review-scope partial|full    TUI · alertas y fallos o todas las canciones")
        print("  --active-review       Priorizar grabaciones dudosas")
        print("  --review-only-suspects    Mostrar solo archivos sospechosos")
    if cmd.name == "url":
        print("  --limit N             Máximo de vídeos")
        print("  --match-title REGEX   Incluir títulos coincidentes")
        print("  --reject-title REGEX  Excluir títulos coincidentes")
    if cmd.name == "compare":
        print("  --no-cache            Calcular las dos huellas de nuevo")
    if cmd.name in ("performance", "audit"):
        print("  --selection-rules RUTA    Archivo de correcciones y preferencias")
    print("  --profile NOMBRE      Aplicar un perfil de configuración")
    print("Consulta ytdl --help para ver todas las opciones agrupadas.")


def expand(argv, parser):
    """Translate a verb into the existing flags without parsing flag values twice."""
    tokens = list(sys.argv[1:] if argv is None else argv)
    pos = 0
    while pos < len(tokens) and tokens[pos] in ("--cli", "--no-tui", "--tui", "--quiet"):
        pos += 1
    if pos == len(tokens) or tokens[pos].startswith("-"):
        return tokens, None
    verb = tokens.pop(pos)
    if verb == "help":
        if len(tokens) == pos:
            print(overview())
            parser.exit()
        verb = tokens.pop(pos)
        tokens.append("--help")
    cmd = BY_NAME.get(verb)
    if not cmd:
        parser.error(f"Comando desconocido {verb!r}. Consulta ytdl --help.")
    tail = tokens[pos:]
    if "--help" in tail or "-h" in tail:
        command_help(cmd)
        parser.exit()
    if "LISTA" in cmd.operand and tail and not tail[0].startswith("-"):
        tail.insert(0, "--file")
    if cmd.switch:
        tail.insert(0, cmd.switch)
    return tokens[:pos] + tail, cmd


def interactive_terminal():
    return all(getattr(stream, "isatty", lambda: False)() for stream in (sys.stdin, sys.stdout))


def resolve_interface(parser, args):
    incompatible = any(
        (
            args.quiet,
            args.interactive,
            args.select,
            args.url,
            args.repair,
            args.audit_library,
            args.performance,
            args.compare_audio,
        )
    )
    if args.tui is True and incompatible:
        parser.error(
            "--tui no admite --quiet, --interactive, --select, --url, --repair ni consultas locales"
        )
    if args.tui is None:
        args.tui = interactive_terminal() and not incompatible
    if args.resume and not args.tui:
        parser.error("Reanudar requiere el panel en una terminal interactiva")
    if args.review_scope and not args.tui:
        parser.error("--review-scope requiere el panel en una terminal interactiva")


def validate_command(parser: argparse.ArgumentParser, args, command):
    if sum(bool(getattr(args, key)) for key in MODES) > 1:
        parser.error("Elige solo una operación entre --dry-run, --verify, --repair y --review")
    if sum(bool(getattr(args, key)) for key in PROVIDERS) > 1:
        parser.error("Elige un solo modelo entre --kev, --decider y --jev")
    if args.review and not any(
        getattr(args, key) is not None and getattr(args, key) is not False for key in SOURCES
    ):
        args.data = "{}"
    if args.resume and (any(getattr(args, k) for k in MODES) or args.update_json):
        parser.error("--resume solo admite la descarga de pendientes")
    if command:
        operation = next((s for s in MODES if getattr(args, s)), None)
        expected = command.switch.removeprefix("--").replace("-", "_")
        if operation != (expected if expected in MODES else None):
            parser.error(f"{command.name} no admite otra operación")
        if "LISTA" in command.operand and args.file is None and args.data is None:
            parser.error(f"Indica una lista con ytdl {command.usage} o usa --data o --profile")
    resolve_interface(parser, args)
