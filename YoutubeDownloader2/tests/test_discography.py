"""Album, medley and lead-credit cases from the second selection audit."""

import json
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import pytest

from ytdl_core import discography, search
from ytdl_core.cache import TTLCache
from ytdl_core.config import Config
from ytdl_core.scorer import rank_results

PENDING = json.loads(Path(__file__).with_name("pending_songs.json").read_text(encoding="utf8"))
REYES, ALVARADO = PENDING


def test_other_artist_is_a_review_hint_only_when_independently_credited():
    from tools.review_titles import alternate_credits

    playlist = {ALVARADO: ["El Shaddai"], "Danny Berríos": ["El Shaddai"], "Marcos Yaroide": []}

    def hit(artist, title, vid):
        return {"artists": [{"name": artist, "id": artist}], "title": title, "videoId": vid}

    results = alternate_credits(
        ALVARADO,
        "El Shaddai",
        playlist,
        [
            hit("Unknown", "El Shaddai", "external"),
            hit("Danny Berrios", "El Shaddai (Karaoke)", "wrong"),
            hit("Marcos Yaroide", "El Shaddai", "CAi_H8Mc6zc"),
            hit("Danny Berrios", "El Shaddai", "TOa1VfWWtWo"),
            hit(ALVARADO, "El Shaddai", "requested"),
        ],
    )
    assert [(r["artist"], r["already_listed"]) for r in results] == [
        ("Danny Berríos", True),
        ("Marcos Yaroide", False),
    ]
    assert results[0]["url"].endswith("TOa1VfWWtWo")


def test_other_artist_can_have_a_feature_credit():
    from tools.review_titles import alternate_credits

    hits = [
        {
            "title": "Cuán Grande (feat. Danilo Montero)",
            "videoId": "6bKvdWjC_o4",
            "artists": [{"name": "Ingrid Rosario", "id": "ingrid"}],
        }
    ]
    assert (
        alternate_credits(REYES, "Cuan Grande", {"Ingrid Rosario": []}, hits)[0]["artist"]
        == "Ingrid Rosario"
    )


def recording(artist, title, album, vid):
    return dict(
        title=title,
        artists=[artist],
        channel=artist,
        album=album,
        id=vid,
        duration=230,
        _source="ytmusic_album",
    )


RELEASES = {
    REYES: [
        recording(REYES, "Eres Grande", "Se Abren Los Cielos", "ubpkBSZsa0w"),
        recording(REYES, "Alza Tus Ojos", "Alza Tus Ojos (Pistas)", "8KKNZhN2J6I"),
        recording(REYES, "Alza Tus Ojos", "Alza Tus Ojos", "zyOpCubam48"),
        recording(REYES, "El Dios De Lo Imposible", "El Dios De Lo Imposible", "ocNvVNfDr_Q"),
    ],
    ALVARADO: [
        recording(ALVARADO, "El Shaddai Mi Capitán (Medley)", "Esencia", "kEh5zoy6I-k"),
        recording(ALVARADO, "Cristo Vive (En Vivo)", "Fuego (En Vivo)", "YVYrrkFPGUo"),
        recording(ALVARADO, "¡Aviva El Fuego!", "Aviva El Fuego", "2e-DLR1hXR0"),
    ],
}


def lookup(artist, song):
    cfg = Config(DEEP_SEARCH=True)
    notes = []
    with (
        patch.object(search, "search_with_variants", return_value=[]),
        patch.object(search, "search_ytmusic_official", return_value=[]),
        patch.object(discography, "artist_catalog", return_value={"tracks": RELEASES[artist]}),
    ):
        pool = search.search_all_sources(
            artist, song, ["youtube"], {"catalog_notes": notes}, config=cfg, cache=False
        )
    return rank_results(pool, artist, song, None, cfg), notes[0]


@pytest.mark.parametrize("artist,song", [(a, s) for a in PENDING for s in PENDING[a]])
def test_pending_titles_do_not_pick_a_nearby_recording(artist, song):
    ranked, note = lookup(artist, song)
    assert ranked == []
    if song == "Fuego":
        assert note == "Album title: Fuego (En Vivo)"
    elif song == "El Shaddai":
        assert "medley" in note and "kEh5zoy6I-k" in note
    else:
        assert note.startswith("No matching track")


@pytest.mark.parametrize(
    "artist,song,expected",
    [
        (REYES, "Alza Tus Ojos", "zyOpCubam48"),
        (ALVARADO, "Cristo Vive", "YVYrrkFPGUo"),
        (ALVARADO, "El Shaddai Mi Capitán (Medley)", "kEh5zoy6I-k"),
        (ALVARADO, "Aviva El Fuego", "2e-DLR1hXR0"),
    ],
)
def test_discography_recovers_real_track_when_keyword_search_is_empty(artist, song, expected):
    ranked, _ = lookup(artist, song)
    assert ranked[0][0]["id"] == expected
    assert ranked[0][1] >= Config.SCORE_THRESHOLD_REJECT
    assert all(score < 0 for _, score, _ in ranked[1:])


def test_cache_miss_then_deep_search_reuses_network_results(tmp_path):
    store = TTLCache("search", root=tmp_path, enabled=True)
    cfg = Config()
    with (
        patch.object(search.caches, "get", return_value=store),
        patch.object(search, "search_with_variants", return_value=[]) as query,
        patch.object(search, "search_ytmusic_official", return_value=[]),
        patch.object(
            discography, "artist_catalog", return_value={"tracks": RELEASES[REYES]}
        ) as scan,
    ):

        def run():
            return search.search_all_sources(REYES, "Alza Tus Ojos", ["youtube"], {}, config=cfg)

        assert run() == []
        scan.assert_not_called()
        query.reset_mock()
        cfg.DEEP_SEARCH = True
        assert len(run()) == 2
        query.assert_not_called()
        cfg.DEEP_SEARCH = False
        assert run() == []


def test_catalog_checks_primary_artist_id_and_ambiguity():
    with patch.object(discography, "YTMusic") as api, patch.object(search, "_pace_source"):
        client = api.return_value
        artist = {"artist": REYES, "browseId": "UC1"}
        client.search.return_value = [artist, dict(artist, browseId="UC2")]
        cfg = Config()
        assert discography.artist_catalog(REYES, cfg, False)["issue"] == "Ambiguous artist"
        client.get_artist.assert_not_called()
        client.search.return_value = [artist]
        client.get_artist.return_value = {"albums": {"results": [{"browseId": "a"}]}}
        lead = {"name": REYES, "id": "UC1"}
        other = {"name": REYES, "id": "UC2"}
        client.get_album.return_value = {
            "title": "Alza Tus Ojos",
            "tracks": [
                {"title": "Alza Tus Ojos", "videoId": vid, "artists": credits}
                for vid, credits in [("wrong", [other, lead]), ("right", [lead])]
            ],
        }
        assert [t["id"] for t in discography.artist_catalog(REYES, cfg, False)["tracks"]] == [
            "right"
        ]


def test_incomplete_scan_retries_then_shares_complete_catalog(tmp_path):
    store = TTLCache("discography", root=tmp_path, enabled=True)
    cfg = Config()
    complete = {"tracks": RELEASES[REYES]}
    with (
        patch.object(discography.caches, "get", return_value=store),
        patch.object(
            discography,
            "_read_artist",
            side_effect=[
                dict(complete, incomplete=True),
                complete,
            ],
        ) as read,
        ThreadPoolExecutor(3) as workers,
    ):
        assert discography.artist_catalog(REYES, cfg)["incomplete"]
        results = list(workers.map(lambda _: discography.artist_catalog(REYES, cfg), range(3)))
        assert results == [complete] * 3
        assert read.call_count == 2
