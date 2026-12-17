"""Show the synchronous model startup before Textual owns the terminal."""

from __future__ import annotations

from time import monotonic

from rich.console import Console
from rich.progress import Progress, SpinnerColumn, TextColumn, TimeElapsedColumn


def startup_phase(message: str) -> str:
    # Only show known phase descriptions. A raw step can contain an endpoint.
    message = message.lower()
    for hints, label in (
        (("already available",), "Reutilizando el servidor activo"),
        (("server ready",), "Comprobando el modelo"),
        (("loading weights", "starting "), "Cargando el modelo · puede tardar varios minutos"),
        (("downloading repository", "fetching ", "repository updates"), "Preparando archivos"),
        (("installing", "syncing", "creating environment"), "Preparando dependencias"),
        (("kernel", "triton", "cuda", "gpu"), "Comprobando aceleración"),
    ):
        if any(hint in message for hint in hints):
            return label
    return "Comprobando el servidor"


def start_model(manager, name: str, events, console: Console, *, tui: bool, quiet: bool) -> None:
    """Keep the normal event history while also painting the not-yet-mounted UI."""
    if quiet or not console.is_terminal:
        manager.start()
        return
    if not console.is_interactive:
        console.print(f"Iniciando {name} · la carga del modelo puede tardar varios minutos")
    started = monotonic()
    progress = Progress(
        SpinnerColumn(style="cyan"),
        TextColumn(f"[bold cyan]{name}[/]"),
        TimeElapsedColumn(),
        TextColumn("{task.description}", markup=False),
        console=console,
        transient=True,
        refresh_per_second=6,
    )
    task = progress.add_task("Iniciando servidor", total=None)

    def step(message):
        # The dashboard will replay this queue when it mounts. Rich already
        # prints each step synchronously in linear mode.
        events.on_info(message)
        progress.update(task, description=startup_phase(message), refresh=True)

    manager.on_step = step
    try:
        with progress:
            manager.start()
    except KeyboardInterrupt:
        manager.stop()
        raise SystemExit(130) from None
    finally:
        manager.on_step = events.on_info
    ready = f"{name} listo en {monotonic() - started:.1f} s"
    console.print(ready, style="bold green")
    if tui:
        events.on_info(ready)
