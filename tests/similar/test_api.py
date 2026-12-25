"""POST /api/similar/next."""

import pytest
from fastapi.testclient import TestClient

from fig.db import Database
from tests.factories import make_profile, make_track
from tests.similar.helpers import World

URL = "/api/similar/next"


@pytest.fixture
def world(client: TestClient) -> World:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    return World(db)


@pytest.fixture
def alex(world: World) -> dict[str, str]:
    return {"X-Fig-Profile": str(world.profile)}


def body(seeds: list[object], **changes: object) -> dict[str, object]:
    lists: dict[str, object] = {"upcoming": [], "recent": [], "skipped": []}
    return {"count": 15, "seeds": seeds, **lists, **changes}


def test_next(client: TestClient, world: World, alex: dict[str, str]) -> None:
    start = world.track(artist="Bänd", year=1980)
    same = world.track(artist="Bänd", year=1980)
    reply = client.post(URL, json=body([start]), headers=alex)
    assert reply.status_code == 200, reply.text
    assert reply.json() == {
        "trackIds": [same],
        "reasons": {str(same): [{"kind": "sameArtist", "name": "Bänd"}, {"kind": "years"}]},
        "artists": "disabled",
    }


def test_the_lists_are_heeded(client: TestClient, world: World, alex: dict[str, str]) -> None:
    start, *songs = world.tracks(5, artist="Bänd")
    lists = {"upcoming": songs[:1], "recent": [songs[2], songs[1]]}
    reply = client.post(URL, json=body([start, start, 999], **lists), headers=alex)
    assert reply.json()["trackIds"] == [songs[3], songs[2], songs[1]]
    reply = client.post(URL, json=body([start], skipped=songs), headers=alex)
    assert reply.json() == {"trackIds": [], "reasons": {}, "artists": "disabled"}


def test_a_new_song_is_found_at_once(
    client: TestClient, world: World, alex: dict[str, str]
) -> None:
    start = world.track(artist="Bänd")
    assert client.post(URL, json=body([start]), headers=alex).json()["trackIds"] == []
    new = world.track(artist="Bänd")
    assert client.post(URL, json=body([start]), headers=alex).json()["trackIds"] == [new]
    world.stats(new, rating=1)
    assert client.post(URL, json=body([start]), headers=alex).json()["trackIds"] == []


def test_two_listeners(client: TestClient, world: World, alex: dict[str, str]) -> None:
    """The library that is kept in memory holds nothing of the one who asked first."""
    with world.db.write() as conn:
        sam = make_profile(conn, "Sam")
        start, first, second = (make_track(conn, artist=f"Band {n}") for n in range(3))
    world.playlist([start, first])
    world.playlist([start, second], profile=sam)
    for _ in range(2):
        reply = client.post(URL, json=body([start]), headers=alex)
        assert reply.json()["trackIds"] == [first]
        reply = client.post(URL, json=body([start]), headers={"X-Fig-Profile": str(sam)})
        assert reply.json()["trackIds"] == [second]


@pytest.mark.parametrize("seeds", [[999], [0, -1, 2**63, 2**80]])
def test_no_seeds(
    client: TestClient, world: World, alex: dict[str, str], seeds: list[object]
) -> None:
    world.track()
    reply = client.post(URL, json=body(seeds), headers=alex)
    assert reply.status_code == 400
    assert reply.json()["error"]["code"] == "no_seeds"


def test_a_missing_starting_song_counts(
    client: TestClient, world: World, alex: dict[str, str]
) -> None:
    start = world.track(artist="Bänd", missing_since=5)
    same = world.track(artist="Bänd")
    assert client.post(URL, json=body([start]), headers=alex).json()["trackIds"] == [same]


@pytest.mark.parametrize(
    "bad",
    [
        {"count": 0},
        {"count": 51},
        {"count": "5"},
        {"seeds": []},
        {"seeds": [1] * 501},
        {"seeds": ["1"]},
        {"seeds": None},
        {"upcoming": [1] * 1001},
        {"upcoming": [1.5]},
        {"recent": [1] * 1001},
        {"skipped": [1] * 1001},
        {"skipped": [True]},
    ],
)
def test_refused(
    client: TestClient, world: World, alex: dict[str, str], bad: dict[str, object]
) -> None:
    reply = client.post(URL, json=body([world.track()]) | bad, headers=alex)
    assert reply.status_code == 400
    assert reply.json()["error"]["code"] == "bad_request"


def test_the_most_that_is_accepted(client: TestClient, world: World, alex: dict[str, str]) -> None:
    start = world.track()
    full = [start] * 1000
    ask = body([start] * 500, count=50, upcoming=full, recent=full, skipped=full)
    assert client.post(URL, json=ask, headers=alex).json()["trackIds"] == []


def test_needs_a_profile(client: TestClient, world: World) -> None:
    reply = client.post(URL, json=body([world.track()]))
    assert reply.status_code == 400
    assert reply.json()["error"]["code"] == "bad_profile"
