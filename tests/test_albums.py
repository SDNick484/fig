"""GET /api/albums/{trackId}/tracks."""

from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fig.db import Database
from tests.factories import make_profile, make_track


@pytest.fixture
def api(app: FastAPI) -> Iterator[tuple[TestClient, Database]]:
    with TestClient(app) as client:
        db: Database = app.state.db
        with db.write() as conn:
            client.headers["X-Fig-Profile"] = str(make_profile(conn))
        yield client, db


def titles(client: TestClient, track_id: int) -> list[str]:
    response = client.get(f"/api/albums/{track_id}/tracks")
    assert response.status_code == 200, response.text
    return [track["title"] for track in response.json()["tracks"]]


def test_the_album_in_disc_and_track_order(api: tuple[TestClient, Database]) -> None:
    client, db = api
    with db.write() as conn:
        album = {"album": "Record", "artist": "Band"}
        last = make_track(conn, title="d2t1", disc_no=2, track_no=1, path="a.flac", **album)
        make_track(conn, title="d1t10", disc_no=1, track_no=10, path="b.flac", **album)
        make_track(conn, title="unnumbered", path="c.flac", **album)
        make_track(conn, title="no disc t2", track_no=2, path="d.flac", **album)
        make_track(conn, title="other album", album="Else", artist="Band")
    assert titles(client, last) == ["no disc t2", "d1t10", "unnumbered", "d2t1"]


def test_missing_tracks_are_left_out_even_when_asked_for_by_one(
    api: tuple[TestClient, Database],
) -> None:
    client, db = api
    with db.write() as conn:
        gone = make_track(conn, title="gone", album="Record", artist="Band", missing_since=5)
        make_track(conn, title="here", album="Record", artist="Band")
    assert titles(client, gone) == ["here"]


def test_same_name_by_another_album_artist_stays_separate(
    api: tuple[TestClient, Database],
) -> None:
    client, db = api
    with db.write() as conn:
        mine = make_track(conn, title="mine", album="Hits", artist="Band")
        make_track(conn, title="guest", album="Hits", artist="Guest", album_artist="Band")
        make_track(conn, title="theirs", album="Hits", artist="Others")
    assert sorted(titles(client, mine)) == ["guest", "mine"]


def test_a_compilation_without_an_album_artist_is_one_album(
    api: tuple[TestClient, Database],
) -> None:
    client, db = api
    with db.write() as conn:
        first = make_track(
            conn, title="one", album="Mix", artist="Alex", compilation_tag=1, track_no=1
        )
        make_track(conn, title="two", album="Mix", artist="Sam", compilation_tag=1, track_no=2)
        make_track(conn, title="own", album="Mix", artist="Alex")
        make_track(
            conn, title="tagged", album="Mix", artist="Sam", album_artist="DJ", compilation_tag=1
        )
    assert titles(client, first) == ["one", "two"]


def test_a_track_without_an_album_has_no_album(api: tuple[TestClient, Database]) -> None:
    client, db = api
    with db.write() as conn:
        loose = make_track(conn, album="", artist="Band")
    assert titles(client, loose) == []


@pytest.mark.parametrize("track_id", ["999", "99999999999999999999"])
def test_unknown_track(api: tuple[TestClient, Database], track_id: str) -> None:
    response = api[0].get(f"/api/albums/{track_id}/tracks")
    assert response.status_code == (404 if track_id == "999" else 400)


def test_needs_a_profile(api: tuple[TestClient, Database]) -> None:
    client, _ = api
    del client.headers["X-Fig-Profile"]
    assert client.get("/api/albums/1/tracks").status_code == 400
