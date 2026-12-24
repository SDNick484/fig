"""Browsing the collection one level at a time."""

import json

import pytest
from fastapi.testclient import TestClient

from fig.db import Database
from tests.collection.test_filter import STATS_TABLE
from tests.factories import make_profile, make_track


@pytest.fixture
def database(client: TestClient) -> Database:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    with db.write() as conn:
        conn.execute(STATS_TABLE)
        client.headers["X-Fig-Profile"] = str(make_profile(conn))
    return db


@pytest.fixture
def add(database: Database):
    def add(**columns: object) -> int:
        with database.write() as conn:
            return make_track(conn, **columns)

    return add


def get(client: TestClient, group: str, *path: str, **params: str) -> dict:
    query = {"group": group, "path": json.dumps(path), **params}
    response = client.get("/api/collection", params=query)
    assert response.status_code == 200, response.text
    return response.json()


def nodes(client: TestClient, group: str, *path: str, **params: str) -> list[dict]:
    return get(client, group, *path, **params)["nodes"]


def labels(client: TestClient, group: str, *path: str, **params: str) -> list[str]:
    return [node["label"] for node in nodes(client, group, *path, **params)]


def titles(client: TestClient, group: str, *path: str, **params: str) -> list[str]:
    return [track["title"] for track in get(client, group, *path, **params)["tracks"]]


def track_ids(client: TestClient, group: str, *path: str, **params: str) -> list[int]:
    query = {"group": group, "path": json.dumps(path), **params}
    response = client.get("/api/collection/track-ids", params=query)
    assert response.status_code == 200, response.text
    return response.json()["ids"]


def test_levels_then_tracks(client: TestClient, add) -> None:
    first = add(artist="Band", album="One", title="A", track_no=1, year=2000)
    add(artist="Band", album="One", title="B", track_no=2, year=2000)

    [artist] = nodes(client, "albumArtist,album")
    assert artist == {
        "key": artist["key"],
        "label": "Band",
        "divider": "B",
        "trackCount": 2,
        "coverTrackId": None,
    }
    [album] = nodes(client, "albumArtist,album", artist["key"])
    assert (album["label"], album["trackCount"], album["coverTrackId"]) == ("One", 2, first)
    assert titles(client, "albumArtist,album", artist["key"], album["key"]) == ["A", "B"]


@pytest.mark.parametrize(
    ("group", "label"),
    [
        ("albumArtist", "Jordan"),
        ("artist", "Sam"),
        ("album", "Record"),
        ("yearAlbum", "1987 - Record"),
        ("year", "1987"),
        ("genre", "Jazz"),
        ("composer", "Alex"),
    ],
)
def test_every_group(client: TestClient, add, group: str, label: str) -> None:
    add(
        album_artist="Jordan",
        artist="Sam",
        album="Record",
        year=2015,
        original_year=1987,
        genre="Jazz",
        composer="Alex",
    )
    assert labels(client, group) == [label]


@pytest.mark.parametrize(
    "group", ["", "mood", "artist,artist", "artist,album,genre,year", "artist,", "Artist"]
)
def test_a_bad_group(client: TestClient, add, group: str) -> None:
    for url in ("/api/collection", "/api/collection/track-ids"):
        response = client.get(url, params={"group": group})
        assert response.status_code == 400, group


@pytest.mark.parametrize(
    "path",
    ["", "x", "{}", '"a"', "[1]", "[null]", '["a","b","c"]', "[" * 3000, "[" * 3000 + "]" * 3000],
)
def test_a_malformed_path(client: TestClient, add, path: str) -> None:
    for url in ("/api/collection", "/api/collection/track-ids"):
        response = client.get(url, params={"group": "artist,album", "path": path})
        assert response.status_code == 400, path[:20]
        assert response.json()["error"]["code"] == "bad_path"


def test_a_path_that_names_nothing(client: TestClient, add) -> None:
    add(artist="Band", album="One")
    assert nodes(client, "artist,album", "Band") == []
    [artist] = nodes(client, "artist,album")
    assert get(client, "artist,album", artist["key"], "nothing") == {"tracks": []}
    assert track_ids(client, "artist,album", "nothing") == []


def test_a_profile_is_needed(client: TestClient, database: Database) -> None:
    del client.headers["X-Fig-Profile"]
    for url in ("/api/collection", "/api/collection/track-ids"):
        assert client.get(url, params={"group": "artist"}).status_code == 400


def test_sorting_and_dividers(client: TestClient, add) -> None:
    names = [
        "The Zebras",
        "An Echo",
        "A Cat",
        "Éclair",
        "eel",
        "Dogs",
        "2 Fish",
        "!Bang",
        "",
        "Theory",
        "The",
    ]
    for name in names:
        add(artist=name)
    found = nodes(client, "artist")
    assert [(node["divider"], node["label"]) for node in found] == [
        ("#", "Unknown"),
        ("#", "!Bang"),
        ("0-9", "2 Fish"),
        ("C", "A Cat"),
        ("D", "Dogs"),
        ("E", "An Echo"),
        ("E", "Éclair"),
        ("E", "eel"),
        ("T", "The"),
        ("T", "Theory"),
        ("Z", "The Zebras"),
    ]


def test_sort_tags_win(client: TestClient, add) -> None:
    add(artist="Sam Young", artist_sort="Young, Sam", album="One", album_sort="Zz")
    add(artist="Moss", album="Two")
    assert [(n["divider"], n["label"]) for n in nodes(client, "artist")] == [
        ("M", "Moss"),
        ("Y", "Sam Young"),
    ]
    assert labels(client, "albumArtist") == ["Moss", "Sam Young"]
    assert labels(client, "album") == ["Two", "One"]


def test_the_most_common_spelling_is_shown(client: TestClient, add) -> None:
    add(artist="the band")
    add(artist="The Band")
    add(artist="The Band")
    add(artist="Band")
    [band] = nodes(client, "artist")
    assert (band["label"], band["trackCount"], band["divider"]) == ("The Band", 4, "B")
    assert len(track_ids(client, "artist", band["key"])) == 4


def test_unknown_is_not_an_artist_called_unknown(client: TestClient, add) -> None:
    empty = add()
    named = add(artist="Unknown")
    found = nodes(client, "artist")
    assert [node["label"] for node in found] == ["Unknown", "Unknown"]
    assert [track_ids(client, "artist", node["key"]) for node in found] == [[empty], [named]]


@pytest.mark.parametrize("group", ["albumArtist", "album", "genre", "composer", "year"])
def test_empty_values_are_unknown(client: TestClient, add, group: str) -> None:
    add()
    assert labels(client, group) == ["Unknown"]


def test_an_unknown_year_and_album(client: TestClient, add) -> None:
    add()
    assert labels(client, "yearAlbum") == ["Unknown"]


def test_compilations(client: TestClient, add) -> None:
    one = add(artist="Sam", album="Hits", compilation_tag=True, track_no=1, year=1990)
    two = add(artist="Alex", album="Hits", compilation_detected=True, track_no=2, year=1970)
    three = add(artist="Sam", album="Hits", album_artist="various artists", track_no=3)
    add(artist="Jordan", album="Best", album_artist="Jordan", compilation_tag=True)
    fake = add(artist="Various Artists", album="Hits")

    found = nodes(client, "albumArtist,album")
    assert found[0]["label"] == "Jordan"
    artist, group = sorted(found[1:], key=lambda node: node["trackCount"])
    assert (group["label"], group["trackCount"]) == ("Various Artists", 3)
    assert (artist["label"], artist["trackCount"]) == ("Various Artists", 1)
    assert group["key"] != artist["key"]
    [hits] = nodes(client, "albumArtist,album", group["key"])
    assert track_ids(client, "albumArtist,album", group["key"], hits["key"]) == [one, two, three]
    assert track_ids(client, "albumArtist", artist["key"]) == [fake]
    # Grouping by artist has no Various Artists of its own.
    assert labels(client, "artist") == ["Alex", "Jordan", "Sam", "Various Artists"]


def test_albums_of_one_name_stay_apart(client: TestClient, add) -> None:
    sam = add(artist="Sam", album="Greatest Hits")
    alex = add(artist="Alex", album="Greatest Hits")
    found = nodes(client, "album")
    assert [node["label"] for node in found] == ["Greatest Hits", "Greatest Hits"]
    assert [track_ids(client, "album", node["key"]) for node in found] == [[alex], [sam]]


def test_albums_below_an_artist_are_by_year(client: TestClient, add) -> None:
    add(artist="Sam", album="Zulu", year=2015, original_year=1980)
    add(artist="Sam", album="Alpha", year=1990)
    add(artist="Sam", album="Beta", year=1990)
    add(artist="Sam", album="Undated")
    [sam] = nodes(client, "artist,album")
    found = nodes(client, "artist,album", sam["key"])
    assert [(node["divider"], node["label"]) for node in found] == [
        ("#", "Undated"),
        ("0-9", "Zulu"),
        ("0-9", "Alpha"),
        ("0-9", "Beta"),
    ]
    # And by name where there is no artist above.
    assert labels(client, "album") == ["Alpha", "Beta", "Undated", "Zulu"]
    [genre] = nodes(client, "genre,album")
    assert labels(client, "genre,album", genre["key"]) == ["Alpha", "Beta", "Undated", "Zulu"]


def test_an_albums_year_is_its_most_common(client: TestClient, add) -> None:
    add(artist="Sam", album="Late", year=2000)
    add(artist="Sam", album="Late", year=2000)
    add(artist="Sam", album="Late", year=1960)
    add(artist="Sam", album="Early", year=1990)
    [sam] = nodes(client, "artist,album")
    assert labels(client, "artist,album", sam["key"]) == ["Early", "Late"]


def test_year_and_album(client: TestClient, add) -> None:
    add(artist="Sam", album="Same", year=2001)
    add(artist="Sam", album="Same", year=1997)
    add(artist="Sam", album="The Other", year=1997)
    add(artist="Sam", album="Undated")
    found = nodes(client, "yearAlbum")
    assert [node["label"] for node in found] == [
        "Undated",
        "1997 - The Other",
        "1997 - Same",
        "2001 - Same",
    ]
    assert len({node["key"] for node in found}) == 4
    assert all(node["coverTrackId"] for node in found)
    years = nodes(client, "year,album")
    assert [(n["label"], n["divider"], n["coverTrackId"]) for n in years] == [
        ("Unknown", "#", None),
        ("1997", "0-9", None),
        ("2001", "0-9", None),
    ]


def test_tracks_are_by_disc_number_and_title(client: TestClient, add) -> None:
    add(artist="Sam", album="One", title="d2t1", disc_no=2, track_no=1)
    add(artist="Sam", album="One", title="The Beta", disc_no=1, track_no=2)
    add(artist="Sam", album="One", title="Alpha", disc_no=1, track_no=2)
    add(artist="Sam", album="One", title="loose")
    cover = add(artist="Sam", album="One", title="first", track_no=1)
    [album] = nodes(client, "album")
    assert titles(client, "album", album["key"]) == ["first", "Alpha", "The Beta", "loose", "d2t1"]
    assert album["coverTrackId"] == cover


def test_track_ids_are_in_the_order_shown(client: TestClient, add) -> None:
    ids = {}
    for artist, album, year, number in [
        ("Zed", "Late", 2000, 1),
        ("Zed", "Early", 1990, 2),
        ("Zed", "Early", 1990, 1),
        ("The Abbots", "Only", 1995, 1),
    ]:
        ids[artist, album, number] = add(artist=artist, album=album, year=year, track_no=number)
    shown = [
        ids["The Abbots", "Only", 1],
        ids["Zed", "Early", 1],
        ids["Zed", "Early", 2],
        ids["Zed", "Late", 1],
    ]
    assert track_ids(client, "albumArtist,album") == shown
    # A level above the tracks that is not an album lists them album by album.
    assert track_ids(client, "albumArtist") == shown
    zed = nodes(client, "albumArtist")[1]
    assert [t["id"] for t in get(client, "albumArtist", zed["key"])["tracks"]] == shown[1:]


def test_the_filter_and_missing_tracks(client: TestClient, add) -> None:
    kept = add(artist="Sam", album="One", title="keep", year=2015, original_year=1980, track_no=2)
    add(artist="Sam", album="One", title="drop", year=1980, original_year=2015, track_no=1)
    add(artist="Alex", album="Two", title="keep", missing_since=5)

    [sam] = nodes(client, "artist,album", filter="year:1980")
    assert (sam["label"], sam["trackCount"]) == ("Sam", 1)
    [one] = nodes(client, "artist,album", sam["key"], filter="year:1980")
    assert (one["trackCount"], one["coverTrackId"]) == (1, kept)
    assert titles(client, "artist,album", sam["key"], one["key"], filter="keep") == ["keep"]
    assert track_ids(client, "artist,album", filter="keep") == [kept]
    assert labels(client, "artist") == ["Sam"]
    assert labels(client, "artist", filter="nowhere") == []


def test_the_filter_uses_the_profile(client: TestClient, add, database: Database) -> None:
    rated = add(artist="Sam")
    add(artist="Alex")
    with database.write() as conn:
        conn.execute(
            "INSERT INTO stats (profile_id, track_id, rating) VALUES (?, ?, 9)",
            (int(client.headers["X-Fig-Profile"]), rated),
        )
    assert track_ids(client, "artist", filter="rating:>4") == [rated]
