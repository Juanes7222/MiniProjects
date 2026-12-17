"""Exercise pre-dashboard feedback without starting a GPU server."""

from io import StringIO
from unittest.mock import Mock

import pytest
from rich.console import Console

from ytdl_core.cli.startup import start_model
from ytdl_core.cli.tui_events import TerminalEvents


@pytest.mark.parametrize("name", ["Decider", "Kev"])
def test_model_wait_is_visible_before_start_returns(name, monkeypatch):
    monkeypatch.setenv("TERM", "xterm-256color")
    output = StringIO()
    console = Console(
        file=output, force_terminal=True, legacy_windows=False, color_system=None, width=115
    )
    events = TerminalEvents()
    manager = Mock(on_step=events.on_info)
    message = f"{name}: loading weights; the first model download may take a while"

    def start():
        assert "Iniciando servidor" in output.getvalue()
        manager.on_step(message)
        text = output.getvalue()
        assert name in text and "Cargando el modelo" in text and "0:00:" in text
        assert "listo" not in text

    manager.start.side_effect = start
    start_model(manager, name, events, console, tui=True, quiet=False)
    assert manager.on_step == events.on_info
    assert events.messages.get_nowait() == ("info", None, message)
    assert f"{name} listo en" in events.messages.get_nowait()[2]
    assert f"{name} listo en" in output.getvalue()


@pytest.mark.parametrize("quiet, terminal", [(True, True), (False, False)])
def test_automation_has_no_animation(quiet, terminal):
    output = StringIO()
    console = Console(file=output, force_terminal=terminal)
    manager = Mock()
    start_model(manager, "Kev", TerminalEvents(), console, tui=False, quiet=quiet)
    manager.start.assert_called_once_with()
    assert not output.getvalue()


@pytest.mark.parametrize("interrupt", [True, False])
def test_interrupted_or_failed_start_never_announces_ready(interrupt):
    output = StringIO()
    console = Console(file=output, force_terminal=True)
    events = TerminalEvents()
    manager = Mock(on_step=events.on_info)
    manager.start.side_effect = KeyboardInterrupt if interrupt else RuntimeError
    with pytest.raises(SystemExit if interrupt else RuntimeError) as error:
        start_model(manager, "Kev", events, console, tui=True, quiet=False)
    if interrupt:
        assert error.value.code == 130
        manager.stop.assert_called_once_with()
    assert manager.on_step == events.on_info
    assert "listo" not in output.getvalue()
