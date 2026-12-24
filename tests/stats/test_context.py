from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fig.db import Database

Headers = dict[str, str]


@pytest.fixture
def set_stats(store: Database, alex: Headers) -> Callable[..., None]:
    def put(track: int, profile: str | None = None, **columns: object) -> None:
        row = {"profile_id": int(profile or alex["X-Fig-Profile"]), "track_id": track, **columns}
        names, marks = ", ".join(row), ", ".join("?" * len(row))
        with store.write() as conn:
            conn.execute(
                f"INSERT INTO stats ({names}) VALUES ({marks})",  # noqa: S608
                list(row.values()),
            )

    return put


def context(client: TestClient, headers: Headers, track: int | str) -> dict[str, Any]:
    response = client.get(f"/api/context/{track}", headers=headers)
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def ids(tracks: list[dict[str, Any]]) -> list[int]:
    return [track["id"] for track in tracks]


def names(albums: list[dict[str, Any]]) -> list[str]:
    return [album["album"] for album in albums]


def test_favorites_order_and_who_qualifies(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    set_stats: Callable[..., None],
) -> None:
    def song(**columns: object) -> int:
        return add_track(artist="Band", album="One", **columns)

    current = song()
    best = song()
    set_stats(best, play_count=1, score=90.0)
    rated = song()
    set_stats(rated, play_count=1, score=60.0, rating=9)
    often = song()
    set_stats(often, play_count=5, score=60.0, rating=4)
    seldom = song()
    set_stats(seldom, play_count=2, score=60.0, rating=4)
    unrated = song()
    set_stats(unrated, play_count=9, score=60.0)
    only_rated = song()
    set_stats(only_rated, rating=10)
    only_skipped = song()
    set_stats(only_skipped, skip_count=3, score=99.0)
    gone = song(missing_since=4)
    set_stats(gone, play_count=1, score=100.0)
    other = add_track(artist="Someone else", album="Two")
    set_stats(other, play_count=1, score=100.0)

    favorites = context(client, alex, current)["favorites"]
    assert ids(favorites) == [best, rated, often, seldom, unrated, only_rated]
    assert favorites[0]["stats"]["score"] == 90.0


def test_favorites_are_ten_and_per_profile(
    client: TestClient,
    alex: Headers,
    add_profile: Callable[[str], int],
    add_track: Callable[..., int],
    set_stats: Callable[..., None],
) -> None:
    sam = str(add_profile("Sam"))
    tracks = [add_track(artist="Band", album="One") for _ in range(12)]
    for number, track in enumerate(tracks):
        set_stats(track, play_count=1, score=float(number))
    assert ids(context(client, alex, tracks[0])["favorites"]) == tracks[:1:-1]
    assert context(client, {"X-Fig-Profile": sam}, tracks[0])["favorites"] == []


def test_other_albums_by_the_album_artist(
    client: TestClient, alex: Headers, add_track: Callable[..., int]
) -> None:
    band = {"album_artist": "Band", "artist": "Band"}
    current = add_track(**band, album="Now", year=2000)
    add_track(**band, album="Now", year=2000)
    second = add_track(**band, album="Old", year=1990, track_no=2)
    first = add_track(**band, album="Old", year=1990, track_no=1)
    # A later disc comes after an earlier one, whatever the track number.
    add_track(**band, album="Old", year=1990, track_no=0, disc_no=2)
    add_track(**band, album="Old", year=1990, track_no=0, missing_since=1)
    guest = add_track(album_artist="Band", artist="Band and Sam", album="New", year=2010)
    reissue = add_track(**band, album="Reissue", year=2020, original_year=1980)
    undated = add_track(**band, album="Undated")
    add_track(**band, album="Gone", year=2015, missing_since=1)
    add_track(**band, album="", year=2015)
    add_track(artist="Other", album="Old", year=1990)

    albums = context(client, alex, current)["albums"]
    assert names(albums) == ["New", "Old", "Reissue", "Undated"]
    assert albums[1] == {
        "album": "Old",
        "albumArtist": "Band",
        "year": 1990,
        "trackCount": 3,
        "coverTrackId": first,
    }
    assert second != first
    assert [a["coverTrackId"] for a in albums] == [guest, first, reissue, undated]
    assert [a["year"] for a in albums] == [2010, 1990, 1980, None]


def test_a_compilation_uses_the_track_artist(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    set_stats: Callable[..., None],
) -> None:
    mix = {"album": "Mix", "compilation_detected": True, "year": 2005}
    current = add_track(**mix, artist="Sam")
    add_track(**mix, artist="Jordan")
    own = add_track(artist="Sam", album="Solo", year=2001)
    elsewhere = add_track(album="Hits", artist="Sam", year=1999, compilation_detected=True)
    add_track(album="Hits", artist="Jordan", year=1999, compilation_detected=True)
    add_track(artist="Jordan", album="Not mine", year=2002)
    for track in (own, elsewhere):
        set_stats(track, play_count=1, score=50.0)

    body = context(client, alex, current)
    assert names(body["albums"]) == ["Solo", "Hits"]
    assert body["albums"][1] == {
        "album": "Hits",
        "albumArtist": "Various Artists",
        "year": 1999,
        "trackCount": 2,
        "coverTrackId": elsewhere,
    }
    assert ids(body["favorites"]) == [own, elsewhere]
    # From the artist's own album, the compilations are not their albums.
    assert context(client, alex, own)["albums"] == []


@pytest.mark.parametrize("compilation", [False, True])
def test_no_artist_gives_nothing(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    set_stats: Callable[..., None],
    compilation: bool,
) -> None:
    current = add_track(artist="", album="One", compilation_detected=compilation)
    other = add_track(artist="", album="Two", compilation_detected=compilation)
    set_stats(other, play_count=1, score=50.0)
    assert context(client, alex, current) == {"favorites": [], "albums": []}


def test_no_album_still_shows_the_artists_albums(
    client: TestClient, alex: Headers, add_track: Callable[..., int]
) -> None:
    current = add_track(artist="Band", album="")
    add_track(artist="Band", album="")
    add_track(artist="Band", album="One")
    assert names(context(client, alex, current)["albums"]) == ["One"]


@pytest.mark.parametrize("track", ["999", "x", "-1", "9" * 30, "9" * 5000])
def test_context_of_an_unknown_track(client: TestClient, alex: Headers, track: str) -> None:
    response = client.get(f"/api/context/{track}", headers=alex)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("path", ["/api/context/home", "/api/context/1"])
def test_context_needs_a_profile(
    client: TestClient, add_track: Callable[..., int], path: str
) -> None:
    add_track()
    assert client.get(path).json()["error"]["code"] == "bad_profile"


def test_home_and_a_track_are_different_routes(
    client: TestClient, alex: Headers, add_track: Callable[..., int]
) -> None:
    track = add_track()
    assert set(context(client, alex, "home")) == {"recent", "newest", "favorites"}
    assert set(context(client, alex, track)) == {"favorites", "albums"}


def test_home_of_an_empty_library(client: TestClient, alex: Headers) -> None:
    assert context(client, alex, "home") == {"recent": [], "newest": [], "favorites": []}


def test_recent_is_the_last_ten_played(
    client: TestClient,
    alex: Headers,
    add_profile: Callable[[str], int],
    add_track: Callable[..., int],
    set_stats: Callable[..., None],
) -> None:
    tracks = [add_track() for _ in range(12)]
    for number, track in enumerate(tracks):
        set_stats(track, play_count=1, score=1.0, last_played=100 - number)
    gone = add_track(missing_since=1)
    set_stats(gone, play_count=1, score=1.0, last_played=500)
    skipped = add_track()
    set_stats(skipped, skip_count=1, score=1.0)
    elsewhere = add_track()
    set_stats(elsewhere, str(add_profile("Sam")), play_count=1, score=1.0, last_played=900)
    assert ids(context(client, alex, "home")["recent"]) == tracks[:10]


def test_newest_albums(client: TestClient, alex: Headers, add_track: Callable[..., int]) -> None:
    for number in range(10):
        add_track(artist="Band", album=f"A{number}", added_at=1000 + number)
    # A track added to an old album brings it forward.
    add_track(artist="Band", album="A0", added_at=5000, track_no=2)
    add_track(artist="Band", album="", added_at=9000)
    add_track(artist="Band", album="Gone", added_at=9000, missing_since=1)
    newest = context(client, alex, "home")["newest"]
    assert names(newest) == ["A0", "A9", "A8", "A7", "A6", "A5", "A4", "A3"]
    assert newest[0]["trackCount"] == 2


def test_a_compilation_is_one_album_at_home(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    set_stats: Callable[..., None],
) -> None:
    for artist in ("Alex", "Sam", "Jordan"):
        track = add_track(artist=artist, album="Mix", compilation_detected=True)
        set_stats(track, play_count=1, score=50.0)
    body = context(client, alex, "home")
    for albums in (body["newest"], body["favorites"]):
        assert [(a["album"], a["albumArtist"], a["trackCount"]) for a in albums] == [
            ("Mix", "Various Artists", 3)
        ]


def test_favorite_albums(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    set_stats: Callable[..., None],
) -> None:
    def album(name: str, *scores: float, unplayed: int = 0, artist: str = "Band") -> None:
        for score in scores:
            set_stats(add_track(artist=artist, album=name), play_count=1, score=score)
        for _ in range(unplayed):
            add_track(artist=artist, album=name)

    for number in range(9):
        album(f"A{number}", *[10.0 + number] * 3)
    album("Best", 100.0, 80.0, 90.0, unplayed=2)
    album("Two only", 100.0, 100.0, unplayed=4)
    album("", 100.0, 100.0, 100.0)
    # Skipped tracks are not played ones.
    for _ in range(3):
        set_stats(add_track(artist="Band", album="Skipped"), skip_count=1, score=99.0)
    for _ in range(3):
        track = add_track(artist="Band", album="Gone", missing_since=1)
        set_stats(track, play_count=1, score=100.0)

    favorites = context(client, alex, "home")["favorites"]
    assert names(favorites) == ["Best", "A8", "A7", "A6", "A5", "A4", "A3", "A2"]
    assert favorites[0]["trackCount"] == 5
