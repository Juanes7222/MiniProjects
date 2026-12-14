"""No network, GPU or local artist index is required to audit the recorded runs."""

import gzip
import json
from pathlib import Path

import pytest

from tools.phase8_manifest import adjusted, catalogue, encode, sample
from tools.phase8_results import compare, validate

DATA = Path(__file__).resolve().parents[1] / "auditoria_song" / "fase8"


def load(name):
    return json.loads((DATA / name).read_text(encoding="utf8"))


def test_frozen_benchmark_is_disjoint_and_blind():
    references = load("referencias.json")
    ids = sample(references)
    assert ids == load("muestra.json")
    assert 386 in ids
    assert (
        len(references)
        == len({r["id"] for r in references})
        == len({r["apple_id"] for r in references})
    )
    pending = set(load("entrada.json"))
    assert not pending.intersection(r["number"] for r in references)
    cases = json.loads(gzip.decompress((DATA / "candidatos.json.gz").read_bytes()))
    assert {r["number"] for r in cases if r["expected"] is None} == pending
    assert {r["number"] for r in cases if r["expected"]} == set(ids)
    assert not any(r.get("rule") or r.get("reference") for r in cases)
    assert (
        sum(
            bool(c["expected"]) and c["expected"][0] not in {t["id"] for t in c["pool"]}
            for c in cases
        )
        == 2
    )


def test_catalogue_requires_matching_album_and_unique_ids():
    row = {
        "Artista solicitado": "Amy",
        "Canción solicitada": "Song",
        "Acción": "Conservar",
        "Resultado": "Confirmada",
        "Fuente": "YT",
        "Otra fuente": "Apple",
        "Crédito encontrado": "Amy",
        "Título encontrado": "Song",
        "Enlace": "https://www.youtube.com/watch?v=abcdefghijk",
        "Otro enlace": "https://music.apple.com/us/song/123",
        "Álbum": "Disc",
        "Nº": "1",
    }
    index = {
        "amy": {
            "channel": "a",
            "tracks": [dict(id="abcdefghijk", title="Song", album="Disc", duration=200)],
        }
    }
    assert len(catalogue([row], index)) == 1
    assert not catalogue([row, row], index)
    assert not catalogue([dict(row, Álbum="Other")], index)
    assert not catalogue([dict(row, Acción="Revisar")], index)


def test_replay_summaries_exclude_unlabelled_requests():
    reports = json.loads(gzip.decompress((DATA / "resultados.json.gz").read_bytes()))
    recorded = load("metricas.json")
    raw = gzip.decompress((DATA / "candidatos.json.gz").read_bytes())
    cases = json.loads(raw)
    trials = adjusted(cases, load("ajustes.json"))
    for row in trials:
        original = next(c for c in cases if row["number"] == c["number"])
        assert original["expected"] is None and row["pool"] == original["pool"]
    for key, manifest in (
        ("phase8", raw),
        ("adj", encode(trials)),
        ("witt", (DATA / "control.json").read_text(encoding="utf8").encode()),
    ):
        result, selected = compare(manifest, reports[key])
        assert result["groups"] == recorded[key]["groups"]
        assert "exact" not in result["groups"]["capture"]["kev"]
        if key == "witt":
            for name in ("decider", "kev"):
                assert selected[name][386]["selected"] == "E_ryat31qT8"
                assert selected[name][386]["questions"]
                assert result["groups"]["catalogue"][name]["changes"] == 0


def test_manifest_or_inference_mismatch_stops_comparison():
    run = {"provider": "kev", "manifest_sha256": "hash", "results": []}
    with pytest.raises(ValueError, match="manifest"):
        validate([], "another", run, "kev")
    case = dict(
        number=1, artist="A", song="B", expected=None, label="capture", pool=[{"id": "abc"}]
    )
    with pytest.raises(ValueError, match="Incomplete replay"):
        validate([case], "hash", run, "kev")
    row = dict(case, reverse=False, pool=1, questions=[["q"]], evaluations=[], selected="abc")
    with pytest.raises(ValueError, match="inference"):
        validate([case], "hash", dict(run, results=[row]), "kev")
    with pytest.raises(ValueError, match="Misaligned"):
        validate([case], "hash", dict(run, results=[dict(row, selected="outside")]), "kev")
