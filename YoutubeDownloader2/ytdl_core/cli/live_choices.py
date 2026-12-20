"""Serial manual choices while the automatic pipeline keeps processing songs."""

from __future__ import annotations

import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path

from ..utils import sanitize_filename
from .manual import stage_choice
from .review import save_feedback


class LiveChoices:
    """One extra staging worker. The batch owns the final state file and reports."""

    def __init__(self, args, config, events):
        self.args, self.config, self.events = args, config, events
        self.lock = threading.Lock()
        self.pool = None
        self.pending = set()
        self.completed = {}

    def bind(self, writer, transfers, stop):
        with self.lock:
            self.writer, self.transfers, self.stop = writer, transfers, stop
            self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="ytdl-choice")

    def submit(self, pair, row):
        with self.lock:
            if self.pool is None:
                return False
            if self.stop.is_set() or self.events.stopped.is_set():
                raise ValueError("El lote está cerrando.")
            if pair in self.pending or "::".join(pair) in self.completed:
                raise ValueError("Esta selección ya está en curso o guardada.")
            self.pending.add(pair)
            self.pool.submit(self._process, pair, dict(row))
            return True

    def close(self):
        # Close admission and drain accepted work before the main writer closes.
        with self.lock:
            pool, self.pool = self.pool, None
        if pool:
            pool.shutdown(wait=True)
        return self.completed

    def _process(self, pair, row):
        from ..result import DownloadResult

        try:
            self.events.stage(*pair, "Elección manual")
            result = self._install(pair, row)
        except Exception as exc:
            detail = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
            result = DownloadResult(
                *pair,
                reason=f"Selección manual · {detail}",
                selection_method="manual",
                final_candidate_id=row["id"],
                matched_title=row.get("title"),
                source=row.get("source"),
            )
        with self.lock:
            self.pending.discard(pair)
            if result.status == "verified":
                self.completed["::".join(pair)] = result
        self.events.on_result(result)

    def _install(self, pair, row):
        key = "::".join(pair)
        root = self.args.output.resolve()
        target = (
            root / sanitize_filename(pair[0]) / f"{sanitize_filename(pair[1])}.{self.args.format}"
        )

        def check(state):
            old = state["downloads"].get(key, {})
            if old.get("status") in ("verified", "downloaded") or (
                old.get("file_path") and Path(old["file_path"]).exists()
            ):
                raise ValueError("Ya hay una grabación guardada. Se conservó el archivo.")
            if (
                not target.resolve().is_relative_to(root)
                or target.is_symlink()
                or target.exists()
                or target.with_name(target.name + target.suffix).exists()
            ):
                raise ValueError("El destino está ocupado o fuera de la biblioteca.")
            return old

        with self.writer.lock:
            previous = check(self.writer.state)
        with stage_choice(self.args, self.config, pair, row, target, self.transfers) as staged:
            result, path, entry = staged
            target.parent.mkdir(parents=True, exist_ok=True)

            def commit(state):
                if check(state) != previous:
                    raise ValueError("La ficha cambió durante la descarga.")
                if previous.get("decision_id"):
                    entry["decision_id"] = previous["decision_id"]
                os.link(path, target)  # exclusive creation, never overwrite a file
                try:
                    save_feedback(
                        self.config,
                        dict(
                            artist=pair[0],
                            song=pair[1],
                            entry=entry,
                            key=key,
                            pin_youtube=entry.get("reviewed_media", "").startswith("youtube:"),
                        ),
                        True,
                    )
                except Exception:
                    target.unlink()
                    raise
                state["downloads"][key] = entry

            self.writer.update(commit)
            return replace(
                result,
                decision_id=entry.get("decision_id"),
                file_path=target,
                status="verified",
                decision_needs_review=False,
                reason=None,
                selection_method="manual",
                selection_snapshot=row.get("training"),
            )
