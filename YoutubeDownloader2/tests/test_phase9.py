"""Title recovery must preserve the boundaries between recordings, releases and credits."""

from unittest.mock import patch

import pytest

from ytdl_core.adaptive import plan_queries
from ytdl_core.config import Config
from ytdl_core.discography import catalog_hint, find_tracks
from ytdl_core.matching import norm, rule_key, title_parts
from ytdl_core.scorer import rank_results
from ytdl_core.search import merge_catalog, search_all_sources, supplement_catalog

ARTIST = "El Grupo"
TRACK = "Alza Tu Voz"
VIDEO = "abcdefghijk"


def video(title, **fields):
    return dict(
        {"id": VIDEO, "title": title, "channel": ARTIST, "duration": 245, "_source": "youtube"},
        **fields,
    )


def catalog(*titles):
    return {
        "tracks": [
            video(
                t, id=VIDEO[:-1] + str(i), artists=[ARTIST], album="Fiesta", _source="ytmusic_album"
            )
            for i, t in enumerate(titles)
        ]
    }


def ranked(title, song=TRACK, **fields):
    return rank_results([video(title, **fields)], ARTIST, song, None, Config())[0]


@pytest.mark.parametrize(
    "title",
    [
        "El Grupo - “Alza Tu Voz” (Audio Oficial)",
        "El Grupo «Alza Tu Voz» Music Video",
        "Alza Tu Voz - El Grupo (Lyric Video) #Evento #Fiesta",
        "El Grupo | Alza Tu Voz | Audio",
        "El Grupo - Alza Tu Voz | Álbum Fiesta (Lyrics)",
        "El Grupo ft. Sol, Luna - Alza Tu Voz (VIDEO OFICIAL)",
        "Alza Tu Voz / El Grupo (Letra)",
        "El Grupo / Alza Tu Voz",
    ],
)
def test_track_metadata_does_not_hide_song(title):
    entry, score, _ = ranked(title)
    assert score >= 25 and entry["_title_similarity"] == 1


@pytest.mark.parametrize(
    "title",
    [
        "El Grupo - Alza Tu Voz / Otra Luz",
        "Alza Tu Voz + Otra Luz",
        "Otra Luz / El Grupo - Alza Tu Voz",
        "El Grupo - Alza Tu Voz (Popurrí)",
        "El Grupo - Alza Tu Voz #Cover",
        "Alza Tu Voz | Álbum Completo",
        "El Grupo | Álbum Alza Tu Voz",
        "El Grupo - Alza Tus Ojos | Álbum Alza Tu Voz",
        "El Grupo - Alza Tu Voz | Álbum Instrumental",
        "El Grupo - Alza Tu Voz | Álbum Fiesta (Karaoke)",
        "Otra Banda Ft. El Grupo - Alza Tu Voz",
        "Outra Música (Alza Tu Voz) #Evento",
    ],
)
def test_conflicts_survive_metadata_cleaning(title):
    assert ranked(title)[1] == -9999


def test_release_metadata_does_not_validate_an_album_or_replace_the_credit():
    assert ranked("El Grupo - Alza Tu Voz | Álbum Fiesta", duration=810)[1] == -9999
    assert ranked("Alza Tu Voz | Álbum El Grupo", channel="Otra Banda")[1] == -9999
    assert ranked("Alza Tu Voz #ElGrupo", channel="Otra Banda")[1] == -9999
    assert ranked("El Grupo - Alza Tu Voz | Álbum Fiesta", artists=["Otra Banda"])[1] == -9999
    assert ranked("El Grupo - Alza Tu Voz (En Vivo Miami)", song="Alza Tu Voz (En Vivo)")[1] >= 25
    assert ranked("El Grupo - Alza Tu Voz", song="Alza Tu Voz (En Vivo)")[1] == -9999
    assert ranked("El Grupo ft. A - Alza Tu Voz", song="Alza Tu Voz (feat. B)")[1] == -9999
    assert ranked("El Grupo ft. A - Alza Tu Voz", song="Alza Tu Voz (feat. A)")[1] >= 25
    assert title_parts(ARTIST, "El Grupo - “Alza Tu Voz” (Audio Oficial)")[0] == "alza tu voz"


def test_medley_diagnostic_without_substituting_a_single_track():
    disc = catalog("Alza Tu Voz / Fiesta")
    rows, note = find_tracks(disc, TRACK)
    assert not rows and "medley" in note
    assert find_tracks(disc, "Alza Tu Voz / Fiesta")[0]
    assert "Album title" in find_tracks(catalog("Otra Luz"), "Fiesta")[1]


def test_catalog_reformulation_is_bounded_and_never_changes_the_request():
    cfg = Config(ARTIST_INDEX={norm(ARTIST): catalog("Digno Eres")})
    hint = catalog_hint(cfg.ARTIST_INDEX[norm(ARTIST)], "Eres Digno")
    plan = plan_queries(ARTIST, "Eres Digno", [], 25, None, {}, [], hint)
    assert len(plan["queries"]) <= 2
    assert plan["queries"][0] == '"Digno Eres" "El Grupo" "Fiesta"'
    assert not plan_queries(ARTIST, "Eres Digno", [], 25, None, {"youtube_id": VIDEO}, [], hint)
    with (
        patch("ytdl_core.search.search_ytmusic_official", return_value=[]),
        patch("ytdl_core.search.search_with_variants", return_value=[]) as scrape,
    ):
        trace = {}
        rows = search_all_sources(
            ARTIST, "Eres Digno", ["youtube"], {"search_trace": trace}, config=cfg, cache=False
        )
    assert trace["queries"][0] == plan["queries"][0]
    assert scrape.call_count == 2 and rows[0]["title"] == "Digno Eres"
    cfg.SELECTION_RULES = {rule_key(ARTIST, "Eres Digno"): {"reject": ["youtube:" + rows[0]["id"]]}}
    assert rank_results(rows, ARTIST, "Eres Digno", None, cfg)[0][1] == -9999


def test_prefixes_are_suggestions_only_and_ambiguous_editions_are_not_rewritten():
    song = "Aunque a veces no lo entienda"
    disc = catalog("Aunque a Veces")
    assert catalog_hint(disc, song)["kind"] == "prefix"
    assert catalog_hint(catalog(song), "Aunque a Veces")["kind"] == "prefix"
    opts = {"catalog_notes": []}
    assert not supplement_catalog([], ARTIST, song, Config(ARTIST_INDEX={norm(ARTIST): disc}), opts)
    assert "Aunque a Veces" in opts["catalog_notes"][0]
    assert not catalog_hint(catalog(song, "Aunque a veces duela"), "Aunque a Veces")
    assert not catalog_hint(catalog("Que Se Abran Los Cielos"), "Que Se Abran Los Cielos (25 años)")
    assert not catalog_hint(catalog("Muéstrame Tu Gloria (Split Track)"), "Muéstrame Tu Gloria")
    assert not catalog_hint(catalog("Digno Eres"), "Eres Digno", "Otro disco")
    assert not catalog_hint(catalog("Eres tú mi fuerza / Otra"), "Eres tú mi fuerza")
    assert not catalog_hint(catalog("Rey Eres Tú"), "Tú Eres Rey (feat. Sol)")


def test_guest_requires_same_id_title_lead_release_and_duration():
    song = "Alza Tu Voz (feat. Sol)"
    canonical = video(song, artists=[ARTIST], album="Fiesta", _source="ytmusic_album")
    clip = video("El Grupo - Alza Tu Voz")
    merged, _ = merge_catalog([clip], [canonical], ARTIST, song, 30)
    assert merged[0]["title"] == song and merged[0]["_display_title"] == clip["title"]
    assert rank_results(merged, ARTIST, song, None, Config())[0][1] >= 25
    for fields in [
        dict(id="other"),
        dict(duration=288),
        dict(artists=["Otra"]),
        dict(album="Otra"),
        dict(title="Alza Tu Voz (Cover)"),
        dict(title="Alza Tu Voz (feat. Luna)"),
    ]:
        source = dict(clip, **fields)
        merged, _ = merge_catalog([source], [canonical], ARTIST, song, 30)
        assert merged[0]["title"] == source["title"] and "_display_title" not in merged[0]
    assert clip["title"] == "El Grupo - Alza Tu Voz"


def test_conflicting_artist_id_is_never_overwritten_by_a_lookup():
    first = video(TRACK, artist_ids=["other"], artists=[ARTIST])
    catalog_track = video(TRACK, artist_ids=["lead"], artists=[ARTIST], _source="ytmusic_album")
    merged, extra = merge_catalog([first], [catalog_track], ARTIST, TRACK, 30)
    assert not extra and merged[0]["artist_ids"] == ["other"]
    assert rank_results(merged, ARTIST, TRACK, None, Config())[0][1] == -9999


def test_same_release_alternatives_do_not_trigger_a_remote_catalogue_scan():
    original = video(TRACK, album="Fiesta", artists=[ARTIST], _source="ytmusic_api")
    index = catalog(TRACK, TRACK, TRACK)
    index["tracks"][1]["album"] = "Otro disco"
    index["tracks"][2]["duration"] += 60
    cfg = Config(ARTIST_INDEX={norm(ARTIST): index}, DEEP_SEARCH=True)
    with patch("ytdl_core.discography.artist_catalog") as fetch:
        result = supplement_catalog([original], ARTIST, TRACK, cfg, {})
    fetch.assert_not_called()
    assert {r["id"] for r in result} == {VIDEO, index["tracks"][0]["id"]}
