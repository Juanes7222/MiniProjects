"""Offline commands do not initialize the downloader or a decision model."""

import json


def run_offline(args, config, console) -> None:
    if getattr(args, "compare_audio", None) or getattr(args, "performance", False):
        import sqlite3
        import subprocess
        from ..audio_match import compare_files, describe
        from ..performance import print_history

        try:
            if args.compare_audio:
                console.print(
                    describe(compare_files(*args.compare_audio, cache=not args.no_cache)),
                    markup=False,
                )
            else:
                print_history(args.output, config.SELECTION_RULES, console)
        except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as exc:
            raise SystemExit(f"No se pudo completar la consulta · {exc}") from exc
        return

    if getattr(args, "audit_library", False):
        from ..library_audit import audit_report
        from ..json_io import write_json_atomic

        try:
            state = json.loads((args.output / config.STATE_FILE).read_text(encoding="utf-8-sig"))
            if not isinstance(state, dict) or not isinstance(state.get("downloads"), dict):
                raise ValueError("El estado de descarga no es válido.")
            report = audit_report(state, config.SELECTION_RULES)
            target = args.output / "selection_audit.json"
            write_json_atomic(target, report)
            console.print(
                f"{report['inspected']} registros · {report['flagged']} para revisar · {target}",
                markup=False,
            )
        except (OSError, ValueError) as exc:
            raise SystemExit(f"Auditoría incompleta · {exc}") from exc
