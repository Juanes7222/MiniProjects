"""Replay measured local audio controls with neutral metadata on a real local model."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from tools.benchmark_recordings import question_controls
from ytdl_core.config import Config
from ytdl_core.decider import DeciderClassifier
from ytdl_core.finalist_audio import strong_match
from ytdl_core.kev import KevClassifier
from ytdl_core.scorer import rank_results


def run(client, samples):
    source = question_controls()[0]
    row = source["pool"][0]
    artist, song = source["artist"], source["song"]
    results = []
    for sample in samples:
        seen = []
        verdict = sample["verdict"]
        if verdict == "match" and not strong_match(sample):
            verdict = "uncertain"

        def audio(a, b):
            seen.append([a["id"], b["id"]])
            return verdict

        pair = [dict(row, id="first"), dict(row, id="second")]
        candidates = [r for r, _, _ in rank_results(pair, artist, song, None, Config())]
        best, ranked = client.select(
            artist, song, candidates, reference_metadata={"_compare_audio": audio}
        )
        results.append(
            dict(
                case=sample["case"],
                verdict=verdict,
                compared=seen,
                selected=best and best["id"],
                gates=ranked[0][0]["_decision_failed_gates"],
                comparison=ranked[0][0].get("_decision_comparison"),
            )
        )
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("provider", choices=["decider", "kev"])
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    cls, port = (KevClassifier, 8009) if args.provider == "kev" else (DeciderClassifier, 8010)
    cfg = Config()
    client = cls(
        url=f"http://127.0.0.1:{args.port or port}",
        threshold=cfg.DECISION_DEFAULT_THRESHOLD,
        max_candidates=cfg.DECISION_MAX_CANDIDATES,
        timeout_seconds=120,
        max_attempts=1,
    )
    client.reuse_enabled = False
    try:
        rows = run(
            client, json.loads((args.folder / "controles_audio.json").read_text(encoding="utf8"))
        )
        report = dict(provider=args.provider, results=rows, transport=client.telemetry())
        (args.folder / f"audio_{args.provider}.json").write_text(
            json.dumps(report, indent=2) + "\n", encoding="utf8"
        )
        print([(row["case"], bool(row["compared"]), row["selected"]) for row in rows])
    finally:
        client.close()


if __name__ == "__main__":
    main()
