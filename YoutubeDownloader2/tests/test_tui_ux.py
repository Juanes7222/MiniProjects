"""Exercise keyboard navigation and rendered layouts without network or real audio."""

import asyncio
import json
import threading
from functools import wraps
from unittest.mock import Mock

import pytest
from textual.widgets import Input, Select

from ytdl_core.cli.arg_parser import parse_args
from ytdl_core.cli.tui import Dashboard
from ytdl_core.cli.tui_compare import Compare
from ytdl_core.cli.tui_events import TerminalEvents
from ytdl_core.cli.tui_session import feedback
from ytdl_core.cli.tui_start import Browser, Launcher
from ytdl_core.config import Config
from ytdl_core.state import load_state, save_state


def scenario(fn):
    @wraps(fn)
    def run(*args, **kwargs):
        return asyncio.run(fn(*args, **kwargs))

    return run


def dashboard(folder, count=3):
    config = Config()
    config.SELECTION_RULES_PATH = str(folder / "rules.json")
    args = parse_args(["review", "--output", str(folder), "--tui"])
    rows = {}
    for i in range(count):
        path = folder / f"{i}.mp3"
        path.write_bytes(b"mock")
        rows[f"Grupo::Tema {i:02d}"] = dict(
            file_path=str(path),
            status="downloaded",
            source="youtube",
            final_candidate_id=f"{i:011d}",
            decision_needs_review=True,
        )
    save_state({"downloads": rows}, folder, config.STATE_FILE)
    return Dashboard(args, config, {}, TerminalEvents(), None)


def lines(app):
    return [line.text for line in app.screen._compositor.render_strips()]


@scenario
async def test_layout_and_tab_memory(tmp_path):
    app = dashboard(tmp_path, 44)
    async with app.run_test(size=(80, 24)) as p:
        await p.pause()
        assert "Revisar" in lines(app)[1] and "Solic." in lines(app)[1]
        assert "Pausa" not in lines(app)[-1] and "Q Salir" in lines(app)[-1]
        await p.press("f", "/", "g", "r", "enter", "pagedown", "pagedown")
        await p.pause(0.3)
        previous = app.selected(), app.table.scroll_y
        assert previous[1] > 0
        await p.press("3", "escape")
        await p.pause(0.3)
        assert app.view == 2 and app.review_filter == 1 and app.search_text == "gr"
        assert (app.selected(), app.table.scroll_y) == previous
        await p.press("escape", "escape")
        assert not app.search_text and not app.review_filter
        await p.resize_terminal(128, 38)
        await p.pause(0.2)
        assert not app.logbox.display
        await p.press("g")
        assert app.logbox.display
        await p.click("#filter-4")
        await p.press("enter")
        assert app.review_reason and app.keys


@scenario
async def test_quick_review_and_undo(tmp_path, monkeypatch):
    app = dashboard(tmp_path)
    log = tmp_path / "audit.jsonl"
    log.write_bytes(b"previous\n")
    app.config.DECISION_CALIBRATION_LOG = str(log)
    before = load_state(tmp_path)
    player = Mock()
    player.poll.return_value = None
    play = Mock(return_value=player)
    monkeypatch.setattr("ytdl_core.cli.tui._play_clip", play)
    async with app.run_test(size=(128, 38)) as p:
        first = app.selected()
        await p.press("o", "v", "a")
        assert app.fast and app.selected() != first and first not in app.pending
        assert play.call_count == 2
        assert app.undo and "1/3" in app.query_one("#progress").content.plain
        await p.press("u")
        assert app.selected() == first and load_state(tmp_path) == before
        assert json.loads((tmp_path / "rules.json").read_text()) == {}
        assert log.read_bytes() == b"previous\n"
        await p.press("s")
        assert first in app.deferred and app.selected() != first
        rejected = app.selected()
        await p.press("x")
        assert rejected in app.pending and app.selected() != rejected
        await p.press("u")
        assert app.selected() == rejected and load_state(tmp_path) == before


@scenario
async def test_undo_refuses_changed_rules(tmp_path):
    app = dashboard(tmp_path)
    async with app.run_test():
        undo = feedback(app.args, app.config, app.pending[app.selected()], True)
        rules = tmp_path / "rules.json"
        rules.write_text('{"unrelated": {}}')
        with pytest.raises(ValueError):
            undo.restore(app.args, app.config)
        assert json.loads(rules.read_text()) == {"unrelated": {}}


@scenario
async def test_pending_notes_shortcuts_and_detail(tmp_path):
    app = dashboard(tmp_path)
    async with app.run_test(size=(80, 24)) as p:
        await p.press("6")
        inbox = app.screen
        for size in [(128, 38), (80, 24)]:
            await p.resize_terminal(*size)
            await p.pause(0.15)
            detail = inbox.query_one("#pending-description")
            assert detail.region.width > 20 and detail.region.right <= size[0]
        first = inbox.selected()
        await p.press("enter")
        assert any("Sin revisar" in line for line in lines(app))
        assert any("Guardar · Ctrl+S" in line and "Ctrl+Intro" in line for line in lines(app))
        await p.press("tab", "n", "o", "t", "a", "ctrl+enter")
        await p.pause(0.25)
        assert inbox.selected() != first
        assert inbox.store.load()[first].note == "nota"
        await p.press("/", "a", "b", "e", "l", "enter")
        assert inbox.visible_rows == [first]
        await p.press("i")
        assert app.screen.query_one("#resolution-status", Select).value == "identified"
        assert app.screen.query_one("#resolution-note", Input).value == "nota"
        await p.press("ctrl+s")
        assert app.screen is inbox and inbox.store.load()[first].status == "identified"


@scenario
async def test_launch_browser_and_modes(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    song = tmp_path / "lista.json"
    song.write_text('{"Grupo":["Luz","Sol"]}')
    launcher = Launcher()
    async with launcher.run_test(size=(80, 24)) as p:
        assert not launcher.query_one("#workers").parent.display
        await p.click("#browse-file")
        assert isinstance(launcher.screen, Browser)
        await p.press("down", "enter")
        assert launcher.query_one("#file", Input).value == str(song)
        assert "2 canciones" in str(launcher.query_one("#preview").content)
        launcher.query_one("#folder", Input).value = str(tmp_path)
        await p.click("#browse-folder")
        await p.press("ctrl+enter")
        assert not isinstance(launcher.screen, Browser)
        assert launcher.query_one("#folder", Input).value == str(tmp_path)
        launcher.query_one("#mode", Select).value = "download"
        launcher.query_one("#format", Select).value = "mp4"
        await p.pause(0.15)
        assert launcher.query_one("#start").region.bottom < 24
        assert str(launcher.query_one("#units").content) == "p"
        launcher.query_one("#quality", Input).value = "0"
        launcher.query_one("#mode", Select).value = "review"
        await p.pause()
        await p.click("#start")
    assert launcher.return_value.review
    assert Launcher().recent == [song]


@scenario
async def test_compare_pin_and_explicit_download(tmp_path):
    app = dashboard(tmp_path)
    rows = [dict(title=f"Tema {i}", source="youtube", id=f"{i:011d}") for i in range(3)]
    enqueue = Mock(return_value=True)
    async with app.run_test(size=(80, 24)) as p:
        comp = Compare(
            app.args, app.config, ("Grupo", "Tema 0"), {}, rows, failure=True, enqueue=enqueue
        )
        await app.push_screen(comp)
        await p.pause()
        rendered = "\n".join(lines(app))
        assert "A Elegir" in rendered and "R Confirmar" in rendered
        assert "≠ Título" in rendered and "Idioma" not in rendered
        await p.press("f", "down")
        assert comp.indices == [0, 2]
        await p.press("enter")
        assert comp.chosen == 1 and not enqueue.called
        await p.press("r", "escape")
        assert not enqueue.called
        await p.press("ctrl+d")
        assert enqueue.call_args.args[0] == rows[2]


def player(code=None):
    process = Mock(returncode=code)
    process.poll.return_value = code
    return process


def comparison(app, enqueue=None):
    rows = [dict(title=f"Tema {i}", source="youtube", id=f"{i:011d}") for i in range(2)]
    return Compare(
        app.args, app.config, ("Grupo", "Tema 0"), {}, rows, failure=True, enqueue=enqueue
    )


@scenario
async def test_keyboard_confirmation_and_cancel(tmp_path):
    app = dashboard(tmp_path)
    enqueue = Mock(return_value=True)
    async with app.run_test(size=(80, 24)) as p:
        await p.press("a", "left", "enter")
        assert app.screen is app.home and not app.undo
        await p.press("x", "enter")
        assert app.undo and len(app.review_done) == 1
        comp = comparison(app, enqueue)
        await app.push_screen(comp)
        await p.press("b", "r")
        assert app.focused.id == "yes" and "Confirmar · Intro" in "\n".join(lines(app))
        assert not enqueue.called
        await p.press("enter")
        enqueue.assert_called_once_with(comp.rows[1], comp.rows)


@scenario
async def test_switch_retries_a_silent_exit_then_finishes_normally(tmp_path, monkeypatch):
    app = dashboard(tmp_path)
    a, b, second_b = player(), player(0), player()
    stream = Mock(side_effect=[a, b, second_b])
    monkeypatch.setattr("ytdl_core.cli.tui_compare.stream_clip", stream)
    async with app.run_test() as p:
        comp = comparison(app)
        await app.push_screen(comp)
        await p.press("1", "2")
        await p.pause(0.4)
        a.kill.assert_called_once()
        assert [c.args[0] for c in stream.call_args_list] == [
            comp.rows[0],
            comp.rows[1],
            comp.rows[1],
        ]
        assert comp.player is second_b and comp.listen_side == 1
        assert "Fragmento terminado" not in str(comp.query_one("#notice").content)
        comp.play_start -= app.args.review_clip_seconds
        second_b.poll.return_value = second_b.returncode = 0
        comp.poll_audio()
        assert "Fragmento terminado" in str(comp.query_one("#notice").content)
        assert comp.player is None and stream.call_count == 3


@scenario
async def test_abandoned_preview_cannot_replace_current_or_retry_forever(tmp_path, monkeypatch):
    app = dashboard(tmp_path)
    stale, active = player(), player()
    waiting, release = threading.Event(), threading.Event()

    def slow_source(*args):
        waiting.set()
        release.wait(3)
        return stale

    replies = iter([player(), slow_source, active, player(0), player(0)])

    def resolve(*args):
        result = next(replies)
        return result(*args) if result is slow_source else result

    stream = Mock(side_effect=resolve)
    monkeypatch.setattr("ytdl_core.cli.tui_compare.stream_clip", stream)
    async with app.run_test() as p:
        comp = comparison(app)
        await app.push_screen(comp)
        try:
            await p.press("1", "2")
            assert await asyncio.to_thread(waiting.wait, 1)
            await p.press("1")
        finally:
            release.set()
        await p.pause(0.2)
        stale.kill.assert_called_once()
        assert comp.player is active and comp.listen_side == 0
        await p.press("2")
        await p.pause(0.6)
        assert stream.call_count == 5 and comp.player is None
        assert "No se pudo reproducir B" in str(comp.query_one("#notice").content)


@scenario
async def test_stopping_during_retry_cancels_the_pending_start(tmp_path, monkeypatch):
    app = dashboard(tmp_path)
    stream = Mock(return_value=player(0))
    monkeypatch.setattr("ytdl_core.cli.tui_compare.stream_clip", stream)
    async with app.run_test() as p:
        comp = comparison(app)
        await app.push_screen(comp)
        await p.press("1", "space")
        await p.pause(0.4)
        assert stream.call_count == 1 and comp.player is None
        assert "Audio detenido" in str(comp.query_one("#notice").content)


@scenario
async def test_local_preview_recovers_from_early_exit(tmp_path, monkeypatch):
    app = dashboard(tmp_path)
    active = player()
    play = Mock(side_effect=[player(0), active])
    monkeypatch.setattr("ytdl_core.cli.tui._play_clip", play)
    async with app.run_test() as p:
        await p.press("l")
        app.tick()
        assert play.call_count == 2 and app.player is active
        await p.press("l")
        active.kill.assert_called_once()
