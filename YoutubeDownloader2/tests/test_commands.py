"""Public commands, profile merging and UI routing without network or model calls."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import Mock

import pytest

from ytdl_core import cli
from ytdl_core.cli import commands
from ytdl_core.cli.arg_parser import build_parser, parse_args
from ytdl_core.cli.inputs import songs_from_json
from ytdl_core.cli.settings import build_config
from ytdl_core.cli.tui_session import History
from ytdl_core.config import Config
from ytdl_core.result import DownloadResult
from ytdl_core.retry_queue import record_retry_queue

ACTIONS = {
    "download songs.json": "--file songs.json",
    "search songs.json": "--file songs.json --dry-run",
    "review": "--review --data {}",
    "review songs.json": "--review --file songs.json",
    "verify songs.json": "--verify --file songs.json",
    "repair songs.json": "--repair --file songs.json",
    "retry": "--retry",
    "resume": "--resume",
    "audit": "--audit-library",
    "performance": "--performance",
    "compare a.wav b.wav": "--compare-audio a.wav b.wav",
    "url https://example.org/a": "--url https://example.org/a",
}


@pytest.mark.parametrize("verb,legacy", ACTIONS.items())
def test_routes(verb, legacy, monkeypatch):
    monkeypatch.setattr(commands, "interactive_terminal", lambda: True)
    args = parse_args(verb.split())
    assert args == parse_args(legacy.split())
    name = verb.split()[0]
    assert args.tui == (name in ("download", "search", "review", "verify", "retry", "resume"))
    if name != "resume":
        assert not parse_args([*verb.split(), "--cli"]).tui
        assert not parse_args(["--no-tui", *verb.split()]).tui
        monkeypatch.setattr(commands, "interactive_terminal", lambda: False)
        assert not parse_args(verb.split()).tui


@pytest.mark.parametrize("cmd", commands.COMMANDS, ids=lambda c: c.name)
def test_command_help(cmd, capsys):
    assert cmd.name in {k.split()[0] for k in ACTIONS}
    with pytest.raises(SystemExit) as ex:
        parse_args([cmd.name, "--help"])
    assert ex.value.code == 0
    text = capsys.readouterr().out
    assert cmd.usage in text
    example = text.split("Ejemplo\n  ytdl ")[1].splitlines()[0]
    parse_args(example.split() + (["--tui"] if cmd.name == "resume" else []))


@pytest.mark.parametrize(
    "options",
    [
        "download",
        "search",
        "verify",
        "repair",
        "url",
        "compare a",
        "download a --verify",
        "review a --dry-run",
        "download a --stage-workers",
        "download a --stage-workers 1 2 3 4 5",
        "download a --stage-workers 2 -3",
        "download a --stage-workers 1 --no-pipeline",
        "download a --delay nan 2",
        "download a --delay 3 2",
        "download a --workers 0",
        "download a --sources youtuube",
        "download a --sources ,",
        "download a --limit 2",
        "download a --preview",
        "download a --skip-fingerprint --force-fingerprint",
        "download a --compare-finalists",
        "download a --min-duration 90 --max-duration 1",
        "download a --tui --cli",
        "download a --quality invalid",
        "review --quiet",
        "search a --report csv",
        "url https://example.org --match-title [",
        "resume --cli",
        "audit --tui",
        "compare a b --review",
        "retry --verify",
        "--data {} --verify --dry-run",
    ],
)
def test_conflicts(options):
    with pytest.raises(SystemExit) as ex:
        parse_args(options.split())
    assert ex.value.code == 2


def test_profile_and_override(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(commands, "interactive_terminal", lambda: True)
    Path("profiles.toml").write_text(
        """[profiles.studio]
file="list.json"
tui=false
kev=true
fixed-workers=true
stage-workers=[4,2,3,1]
[profiles.offline]
compare-audio=["first.flac","second.flac"]
[profiles.bad]
tui="false"
[profiles.both]
kev=true
decider=true
""",
        encoding="utf8",
    )
    args = parse_args(["download", "--profile", "studio"])
    assert not args.tui and args.kev
    cfg = build_config(args)
    assert not cfg.ADAPT_WORKERS
    assert [cfg.SEARCH_WORKERS, cfg.VERIFY_WORKERS, cfg.DOWNLOAD_WORKERS, cfg.POST_WORKERS] == [
        4,
        2,
        3,
        1,
    ]
    args = parse_args("download other.json --profile studio --tui --decider".split())
    assert args.decider and not args.kev and args.tui and args.file == Path("other.json")
    assert parse_args(["--profile", "offline"]).compare_audio == [
        Path("first.flac"),
        Path("second.flac"),
    ]
    for p in ("both", "bad"):
        with pytest.raises(SystemExit):
            parse_args(["retry", "--profile", p])


def test_list_reader(tmp_path):
    file = tmp_path / "á.json"
    file.write_text('{"A":["B","B","C"]}', encoding="utf-8-sig")
    assert songs_from_json(file) == {"A": ["B", "C"]}
    assert songs_from_json(None, '{"A":{"B":{"status":"verified"}}}') == {"A": ["B"]}
    for invalid in ("[]", '{"A":"Hello"}', '{"A":[null]}', '{"A":[" "]}', '{"A":{"B":"x"}}'):
        with pytest.raises(ValueError):
            songs_from_json(None, invalid)


@pytest.mark.parametrize(
    "cmd",
    ["download songs.json", "search songs.json", "review", "verify songs.json", "retry", "resume"],
)
def test_interactive_main_uses_dashboard(cmd, monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    Path("songs.json").write_text('{"Artist":["Song"]}')
    record_retry_queue(
        tmp_path, [DownloadResult("Artist", "Song", status="failed", reason="timeout")]
    )
    h = History(tmp_path)
    h.begin([("Artist", "Song")], "opus")
    h.close()
    monkeypatch.setattr(commands, "interactive_terminal", lambda: True)
    monkeypatch.setattr(sys, "argv", ["ytdl", *cmd.split(), "--output", str(tmp_path)])
    panel = Mock()
    monkeypatch.setattr("ytdl_core.cli.tui.Dashboard", panel)
    monkeypatch.setattr(cli, "MusicDownloader", Mock())
    monkeypatch.setattr(cli, "check_ffmpeg", Mock())
    cli.main()
    panel.return_value.run.assert_called_once_with()
    args, _, songs, *_ = panel.call_args.args
    assert args.tui
    if cmd == "resume":
        assert args.format == "opus" and args.skip_existing and args.resume_session
    assert songs == ({} if cmd == "review" else {"Artist": ["Song"]})


def test_launcher_and_non_tty(monkeypatch):
    launcher = Mock()
    launcher.return_value.run.return_value = None
    monkeypatch.setattr("ytdl_core.cli.tui_start.Launcher", launcher)
    monkeypatch.setattr(commands, "interactive_terminal", lambda: True)
    monkeypatch.setattr(sys, "argv", ["ytdl"])
    cli.main()
    launcher.return_value.run.assert_called_once_with()
    monkeypatch.setattr(commands, "interactive_terminal", lambda: False)
    with pytest.raises(SystemExit) as error:
        cli.main()
    assert error.value.code == 2
    monkeypatch.setattr(sys, "argv", ["ytdl", "review", "--tui"])
    with pytest.raises(SystemExit, match="terminal interactiva"):
        cli.main()


def test_offline_commands_and_legacy(tmp_path):
    (tmp_path / Config().STATE_FILE).write_text('{"downloads":{}}')
    for command in ("audit", "--audit-library", "performance", "--performance"):
        result = subprocess.run(
            [sys.executable, "-m", "ytdl_core", command, "--output", str(tmp_path)],
            capture_output=True,
            encoding="utf8",
            timeout=20,
        )
        assert result.returncode == 0, result.stderr
        assert "\x1b[" not in result.stdout
    assert json.loads((tmp_path / "selection_audit.json").read_text())["inspected"] == 0


def test_log_cannot_truncate_input(tmp_path, monkeypatch):
    file = tmp_path / "list.json"
    file.write_text('{"A":["B"]}')
    monkeypatch.setattr(sys, "argv", ["ytdl", "download", str(file), "--log-file", str(file)])
    with pytest.raises(SystemExit, match="entrada"):
        cli.main()
    assert file.read_text() == '{"A":["B"]}'


def test_parser_documentation():
    help_text = build_parser().format_help()
    assert all(c.usage in help_text for c in commands.COMMANDS)
    assert "--no-tui" in help_text and "--stage-workers" in help_text


@pytest.mark.parametrize("name", ["download", "url", "repair", "search", "retry"])
def test_linear_handlers_no_network(tmp_path, monkeypatch, name):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(commands, "interactive_terminal", lambda: True)
    monkeypatch.setattr(cli, "check_ffmpeg", Mock())
    monkeypatch.setattr(cli, "configure_fpcalc", lambda: "fpcalc")
    file = tmp_path / "songs.json"
    file.write_text('{"Artista":["Tema"]}')
    ready = DownloadResult("Artista", "Tema", status="downloaded", fingerprint_verified=True)
    missing = DownloadResult("Artista", "Tema", status="failed", reason="timeout")
    dl = Mock()
    dl.verify_library.return_value = [missing]
    dl.download_batch.return_value = [ready]
    dl.download_url_results.return_value = [ready]
    monkeypatch.setattr(cli, "MusicDownloader", Mock(return_value=dl))
    search = Mock(return_value=[])
    monkeypatch.setattr("ytdl_core.cli.dry_run.search_all_sources", search)
    argv = ["ytdl", name]
    if name == "url":
        argv.extend(["https://example.org/track", "--report", "csv", "--limit", "4"])
    elif name == "retry":
        record_retry_queue(tmp_path, [missing])
    else:
        argv.append(str(file))
    monkeypatch.setattr(sys, "argv", [*argv, "--output", str(tmp_path), "--cli", "--quiet"])
    cli.main()
    if name == "url":
        assert dl.download_url_results.call_args.kwargs["max_downloads"] == 4
        assert list(tmp_path.glob("download_report_*.csv"))
    elif name == "search":
        search.assert_called_once()
        dl.download_batch.assert_not_called()
    else:
        assert dl.download_batch.call_args.kwargs["songs"] == {"Artista": ["Tema"]}
        assert dl.verify_library.called == (name == "repair")
    assert file.read_text() == '{"Artista":["Tema"]}'


def test_quiet_overrides_auto_panel(monkeypatch):
    monkeypatch.setattr(commands, "interactive_terminal", lambda: True)
    assert not parse_args(["--file", "songs.json", "--quiet"]).tui
    assert not parse_args(["--file", "songs.json", "--select", "--preview"]).tui
    assert not parse_args(["download", "songs.json", "--interactive"]).tui
