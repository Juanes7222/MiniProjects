"""Estimate acceptance from observed labels, separately for each decision model."""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path

from ytdl_core.json_io import write_json_atomic
from ytdl_core.matching import load_rules, norm
from ytdl_core.recording import VERSION


def artist_split(artist):
    bucket = int(hashlib.sha256(norm(artist).encode()).hexdigest(), 16) % 10
    return "train" if bucket < 6 else "calibrate" if bucket < 8 else "test"


def reviewed(rules):
    """One current label per request and recording. Never infer negatives from other hits."""
    for key, rule in rules.items():
        last = {}
        for event in rule.get("history", []):
            last[event["media"]] = event
        for code, event in last.items():
            label = event["accepted"]
            if type(label) is not bool or code not in rule.get("accept" if label else "reject", []):
                continue
            snapshot = event.get("training")
            if not snapshot or snapshot.get("media") != code:
                continue
            artist = key.split("::", 1)[0]
            yield artist, snapshot, int(label)


def reward_samples(rules, provider, model):
    for artist, snapshot, label in reviewed(rules):
        if (
            str(snapshot.get("provider")).lower() == provider
            and snapshot.get("model") == model
            and snapshot.get("contract") == VERSION
            and snapshot.get("score") is not None
        ):
            split = "test" if artist_split(artist) == "test" else "calibrate"
            yield artist, split, snapshot["score"], label, True


def album_samples(data):
    for row in data["results"]:
        if row["reverse"] or row["label"] != "album_score":
            continue
        if len(row["evaluations"]) != 1:
            raise ValueError("Expected exactly one evaluated candidate")
        item = row["evaluations"][0]
        yield (
            row["artist"],
            row["split"],
            item["score"],
            int(item["id"] in row["expected"]),
            bool(row["selected"]),
        )


def calibrate(rows):
    from sklearn.linear_model import LogisticRegression
    from sklearn.preprocessing import StandardScaler
    from sklearn.metrics import brier_score_loss

    rows = list(rows)
    by_artist = {}
    for artist, split, score, _, _ in rows:
        if split not in ("calibrate", "test") or not 0 <= score <= 1:
            raise ValueError("Invalid split or score")
        if by_artist.setdefault(norm(artist), split) != split:
            raise ValueError("Artist repeated between calibration and test")
    cal = [r for r in rows if r[1] == "calibrate"]
    test = [r for r in rows if r[1] == "test"]
    if any({r[3] for r in part} != {0, 1} for part in (cal, test)):
        raise ValueError("Both calibration and test need independent positive and negative labels")
    x = [[r[2]] for r in cal]
    z = StandardScaler().fit(x)
    lr = LogisticRegression().fit(z.transform(x), [r[3] for r in cal])
    scale = float(lr.coef_[0, 0] / z.scale_[0])
    if scale <= 0:
        raise ValueError("No positive calibration slope")
    raw = [r[2] for r in test]
    prob = lr.predict_proba(z.transform([[x] for x in raw]))[:, 1]
    y = [r[3] for r in test]
    return dict(
        scale=scale,
        offset=float(lr.intercept_[0] - scale * z.mean_[0]),
        calibration=len(cal),
        test=len(test),
        artists={s: list(by_artist.values()).count(s) for s in ("calibrate", "test")},
        raw_brier=float(brier_score_loss(y, raw)),
        brier=float(brier_score_loss(y, prob)),
        positives=sum(y),
        negatives=len(test) - sum(y),
        accepted_before=[sum(r[4] for r in test if r[3] == label) for label in (0, 1)],
        accepted_at_half=[
            sum(int(r[4] and p >= 0.5) for r, p in zip(test, prob, strict=True) if r[3] == label)
            for label in (0, 1)
        ],
    )


def compare(paths):
    report = {}
    signatures = set()
    for path in paths:
        data = json.loads(path.read_text(encoding="utf8"))
        digest = data["manifest_sha256"]
        signatures.add(
            (
                digest,
                tuple(
                    (
                        r["artist"],
                        r["song"],
                        r["label"],
                        r["reverse"],
                        tuple(sorted(e["id"] for e in r["evaluations"])),
                    )
                    for r in data["results"]
                ),
            )
        )
        provider = data["provider"]
        if provider in report:
            raise ValueError("Duplicate provider")
        controls = [
            r
            for r in data["results"]
            if not r["reverse"] and r["label"] not in ("album_score", "capture")
        ]
        report[provider] = dict(
            album=calibrate(album_samples(data)),
            capture=data["capture"],
            selected={
                r["song"]: r["selected"]
                for r in data["results"]
                if r["label"] == "capture" and not r["reverse"]
            },
            controls=len(controls),
            correct=sum(r["selected"] in (r["expected"] or [None]) for r in controls),
            control_order_changes=data["controls"]["order_changes"],
        )
    if len(signatures) != 1:
        raise ValueError("Manifests or evaluated candidates differ")
    return dict(
        scope="Balanced single-candidate release study. Soft album reference. Not general human acceptance.",
        manifest_sha256=digest,
        contract=VERSION,
        providers=report,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--benchmarks", type=Path, nargs="+")
    group.add_argument("--feedback", type=Path)
    parser.add_argument("--provider", choices=["kev", "decider"])
    parser.add_argument("--model")
    args = parser.parse_args()
    if args.benchmarks:
        result = compare(args.benchmarks)
    else:
        if not args.provider or not args.model:
            parser.error("Specify --provider and --model for human calibration")
        result = dict(
            calibrate(reward_samples(load_rules(args.feedback), args.provider, args.model)),
            scope="human",
            provider=args.provider,
            model=args.model,
            contract=VERSION,
        )
    write_json_atomic(args.output, result)
