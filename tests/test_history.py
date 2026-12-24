"""GET /api/history."""

import time

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.factories import make_profile, make_track


@pytest.fixture
def who(app: FastAPI) -> dict[str, str]:
    with app.state.db.write() as conn:
        return {"X-Fig-Profile": str(make_profile(conn, "Alex"))}


def play(
    app: FastAPI, who: dict[str, str], rows: list[tuple[int, int]], kind: str = "play"
) -> None:
    """One play for each (track, time)."""
    with app.state.db.write() as conn:
        first = conn.execute("SELECT count(*) FROM plays").fetchone()[0]
        conn.executemany(
            "INSERT INTO plays (profile_id, event_id, track_id, kind, fraction, at)"
            " VALUES (?, ?, ?, ?, 1.0, ?)",
            [
                (who["X-Fig-Profile"], f"e{first + n}", track, kind, at)
                for n, (track, at) in enumerate(rows)
            ],
        )


def history(client: TestClient, who: dict[str, str], query: str) -> dict:
    reply = client.get(f"/api/history?{query}", headers=who)
    assert reply.status_code == 200, reply.text
    return reply.json()


def test_by_play_newest_first_without_skips_or_other_listeners(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    with app.state.db.write() as conn:
        sam = {"X-Fig-Profile": str(make_profile(conn, "Sam"))}
        kept = make_track(conn, title="One", artist="A", album="X")
        # A song that is gone from the library is still part of the history.
        gone = make_track(conn, title="Two", artist="B", album="Y", missing_since=5)
    play(app, who, [(kept, 100), (gone, 200), (kept, 300)])
    play(app, who, [(kept, 400)], kind="skip")
    play(app, sam, [(gone, 500)])

    body = history(client, who, "by=play")
    assert body["total"] == 3
    assert body["items"][1] == {
        "at": 200,
        "plays": 1,
        "trackId": gone,
        "title": "Two",
        "artist": "B",
        "album": "Y",
    }
    assert [item["at"] for item in body["items"]] == [300, 200, 100]


def test_since_is_included_and_until_is_not(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    with app.state.db.write() as conn:
        track = make_track(conn, artist="A", album="X")
    play(app, who, [(track, 100), (track, 200), (track, 300)])
    assert [i["at"] for i in history(client, who, "by=play&since=200&until=300")["items"]] == [200]
    for by in ("track", "artist", "album"):
        body = history(client, who, f"by={by}&since=200&until=300")
        assert [item["plays"] for item in body["items"]] == [1], by
        assert history(client, who, f"by={by}&since=301") == {"total": 0, "items": []}


def test_the_most_played_first_and_then_by_name(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    with app.state.db.write() as conn:
        top = make_track(conn, title="Z", artist="zed", album="Zoo")
        second = make_track(conn, title="b", artist="Bea", album="Beta")
        first = make_track(conn, title="A", artist="abe", album="alpha")
    play(app, who, [(top, 1), (top, 2), (second, 3), (first, 4)])

    tracks = history(client, who, "by=track")["items"]
    assert [(i["trackId"], i["plays"], i["at"]) for i in tracks] == [
        (top, 2, None),
        (first, 1, None),
        (second, 1, None),
    ]
    artists = history(client, who, "by=artist")["items"]
    assert [i["artist"] for i in artists] == ["zed", "abe", "Bea"]
    assert artists[0] == {
        "at": None,
        "plays": 2,
        "trackId": None,
        "title": "",
        "artist": "zed",
        "album": "",
    }
    albums = history(client, who, "by=album")["items"]
    assert [(i["album"], i["artist"], i["trackId"]) for i in albums] == [
        ("Zoo", "zed", None),
        ("alpha", "abe", None),
        ("Beta", "Bea", None),
    ]


def test_an_album_is_its_name_and_its_grouping_artist(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    with app.state.db.write() as conn:
        tracks = [
            make_track(conn, artist="A", album="Hits"),
            make_track(conn, artist="B", album="Hits"),
            make_track(conn, artist="C", album="Mix", compilation_tag=True),
            make_track(conn, artist="D", album="Mix", compilation_tag=True),
            make_track(conn, artist="E", album_artist="Band", album="Live"),
            make_track(conn, artist="F", album_artist="Band", album="Live"),
            make_track(conn),  # no album and no artist
        ]
    play(app, who, [(track, 1) for track in tracks])

    body = history(client, who, "by=album")
    assert body["total"] == 4
    assert [(i["album"], i["artist"], i["plays"]) for i in body["items"]] == [
        ("Live", "Band", 2),
        ("Mix", "Various Artists", 2),
        ("Hits", "A", 1),
        ("Hits", "B", 1),
    ]
    assert history(client, who, "by=artist")["total"] == 6  # the empty name is not an artist


@pytest.mark.parametrize("by", ["play", "track", "artist", "album"])
def test_pages_neither_repeat_nor_skip_equal_rows(
    client: TestClient, app: FastAPI, who: dict[str, str], by: str
) -> None:
    with app.state.db.write() as conn:
        tracks = [
            make_track(conn, title="Same", artist=f"Artist {n:02}", album="Same") for n in range(23)
        ]
    play(app, who, [(track, 50) for track in tracks])

    seen = []
    for offset in range(0, 28, 7):
        body = history(client, who, f"by={by}&limit=7&offset={offset}")
        assert body["total"] == 23
        seen += [(item["trackId"], item["artist"]) for item in body["items"]]
    assert len(seen) == len(set(seen)) == 23
    assert history(client, who, f"by={by}&offset=100") == {"total": 23, "items": []}


@pytest.mark.parametrize(
    "query",
    ["", "by=year", "by=play&limit=0", "by=play&limit=201", "by=play&offset=-1", "by=play&since=x"],
)
def test_queries_that_are_refused(client: TestClient, who: dict[str, str], query: str) -> None:
    assert client.get(f"/api/history?{query}", headers=who).status_code == 400


def test_history_needs_a_profile(client: TestClient) -> None:
    assert client.get("/api/history?by=play").status_code == 400


def test_history_of_100_000_plays_is_quick(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    with app.state.db.write() as conn:
        tracks = [
            make_track(conn, artist=f"Artist {n % 900}", album=f"Album {n // 12}")
            for n in range(15_000)
        ]
    now = int(time.time())
    play(app, who, [(tracks[n * 7 % len(tracks)], now - n * 60) for n in range(100_000)])

    for by in ("play", "track", "artist", "album"):
        for query in (f"by={by}", f"by={by}&since=0&offset=500&limit=200"):
            started = time.perf_counter()
            body = history(client, who, query)
            seconds = time.perf_counter() - started
            assert body["items"]
            assert seconds < 0.3, f"{query}: {seconds:.3f} s"
