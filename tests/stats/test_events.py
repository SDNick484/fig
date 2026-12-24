import json
import math
import time
from collections.abc import Callable
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fig.db import Database

Headers = dict[str, str]
StatsOf = Callable[[Headers, int], dict[str, Any]]
NOTHING = {
    "playCount": 0,
    "skipCount": 0,
    "score": None,
    "rating": None,
    "firstPlayed": None,
    "lastPlayed": None,
}


def event(track: int, ident: str = "e1", **changes: object) -> dict[str, object]:
    return {"id": ident, "trackId": track, "kind": "play", "fraction": 0.5, "at": 1000, **changes}


def send(client: TestClient, headers: Headers, *events: dict[str, object]) -> list[str]:
    response = client.post("/api/events", json={"events": list(events)}, headers=headers)
    assert response.status_code == 200, response.text
    accepted: list[str] = response.json()["accepted"]
    return accepted


def plays(store: Database) -> list[tuple[object, ...]]:
    with store.read() as conn:
        rows = conn.execute("SELECT event_id, track_id, kind, fraction, at FROM plays")
        return sorted(tuple(row) for row in rows)


def times(store: Database) -> list[tuple[object, ...]]:
    """The times of each play as (at, started_at), sorted by event."""
    with store.read() as conn:
        rows = conn.execute("SELECT event_id, at, started_at FROM plays ORDER BY event_id")
        return [(at, started) for _, at, started in rows]


def test_a_play_counts_in_full(
    client: TestClient, alex: Headers, add_track: Callable[..., int], stats_of: StatsOf
) -> None:
    track = add_track()
    assert send(client, alex, event(track, fraction=0.5)) == ["e1"]
    assert stats_of(alex, track) == {
        **NOTHING,
        "playCount": 1,
        "score": 50.0,
        "firstPlayed": 1000,
        "lastPlayed": 1000,
    }


def test_the_score_uses_the_counts_from_before(
    client: TestClient, alex: Headers, add_track: Callable[..., int], stats_of: StatsOf
) -> None:
    track = add_track()
    send(client, alex, event(track, "a"), event(track, "b"))
    assert stats_of(alex, track)["score"] == 75.0
    send(client, alex, event(track, "c", kind="skip", fraction=0.2))
    stats = stats_of(alex, track)
    assert (stats["playCount"], stats["skipCount"]) == (2, 1)
    assert stats["score"] == pytest.approx((75 * 2 + 20) / 3)


def test_a_skip_is_not_a_play(
    client: TestClient, alex: Headers, add_track: Callable[..., int], stats_of: StatsOf
) -> None:
    track = add_track()
    send(client, alex, event(track, kind="skip", fraction=0.1))
    assert stats_of(alex, track) == {**NOTHING, "skipCount": 1, "score": 5.0}


def test_a_repeated_id_changes_nothing(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    stats_of: StatsOf,
    store: Database,
) -> None:
    track, other = add_track(), add_track()
    assert send(client, alex, event(track), event(track)) == ["e1"]
    once = stats_of(alex, track)
    assert once["playCount"] == 1
    assert send(client, alex, event(track)) == ["e1"]
    assert send(client, alex, event(other, kind="skip", at=2000)) == ["e1"]
    assert stats_of(alex, track) == once
    assert stats_of(alex, other) == NOTHING
    assert plays(store) == [("e1", track, "play", 1.0, 1000)]


def test_unknown_tracks_are_accepted_and_dropped(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    stats_of: StatsOf,
    store: Database,
) -> None:
    track = add_track()
    batch = [
        event(999_999, "a"),
        event(2**70, "b"),
        event(-1, "c"),
        event(0, "d"),
        event(track, "e"),
    ]
    assert send(client, alex, *batch) == ["a", "b", "c", "d", "e"]
    assert stats_of(alex, track)["playCount"] == 1
    assert [row[0] for row in plays(store)] == ["e"]


def test_a_missing_track_still_counts(
    client: TestClient, alex: Headers, add_track: Callable[..., int], stats_of: StatsOf
) -> None:
    track = add_track(missing_since=5)
    send(client, alex, event(track))
    assert stats_of(alex, track)["playCount"] == 1


@pytest.mark.parametrize("ahead", [1, 10**6, 10**30])
def test_a_time_in_the_future_is_now(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    stats_of: StatsOf,
    ahead: int,
) -> None:
    track = add_track()
    before = int(time.time())
    send(client, alex, event(track, at=before + 100 + ahead))
    stats = stats_of(alex, track)
    assert before <= stats["firstPlayed"] == stats["lastPlayed"] <= int(time.time())


@pytest.mark.parametrize(("at", "stored"), [(-(10**30), 0), (-1, 0), (1234.9, 1234)])
def test_odd_times(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    stats_of: StatsOf,
    at: float,
    stored: int,
) -> None:
    track = add_track()
    send(client, alex, event(track, at=at))
    assert stats_of(alex, track)["lastPlayed"] == stored


def test_late_events_apply_as_they_arrive(
    client: TestClient, alex: Headers, add_track: Callable[..., int], stats_of: StatsOf
) -> None:
    track = add_track()
    send(client, alex, event(track, "new", at=5000))
    send(client, alex, event(track, "old", at=1000, kind="skip", fraction=0.0))
    send(client, alex, event(track, "older", at=2000))
    stats = stats_of(alex, track)
    assert (stats["firstPlayed"], stats["lastPlayed"]) == (2000, 5000)
    # 50, then the skip as the second event, then the play as the third.
    assert stats["score"] == pytest.approx(((50 * 1 + 0) / 2 * 2 + 100) / 3)
    send(client, alex, event(track, "middle", at=3000))
    assert (stats_of(alex, track)["firstPlayed"], stats_of(alex, track)["lastPlayed"]) == (
        2000,
        5000,
    )


@pytest.mark.parametrize(("sent", "stored"), [(-0.5, 0.0), (0.25, 0.25), (1.5, 1.0), (0, 0.0)])
def test_a_fraction_is_clamped(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    stats_of: StatsOf,
    store: Database,
    sent: float,
    stored: float,
) -> None:
    track = add_track()
    send(client, alex, event(track, kind="skip", fraction=sent))
    assert plays(store)[0][3] == stored
    assert stats_of(alex, track)["score"] == stored * 50


def test_a_start_is_stored_as_a_whole_number(
    client: TestClient, alex: Headers, add_track: Callable[..., int], store: Database
) -> None:
    track = add_track()
    send(client, alex, event(track, "a", at=1000, startedAt=800.7))
    assert times(store) == [(1000, 800)]


def test_an_event_without_a_start_stores_null(
    client: TestClient, alex: Headers, add_track: Callable[..., int], store: Database
) -> None:
    track = add_track()
    send(client, alex, event(track, "a", at=1000))
    send(client, alex, {**event(track, "b", at=1000), "startedAt": None})
    assert times(store) == [(1000, None), (1000, None)]


@pytest.mark.parametrize(("sent", "stored"), [(1500, 1000), (-20, 0), (0, 0), (1000, 1000)])
def test_a_start_is_clamped_to_the_range(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    store: Database,
    sent: float,
    stored: int,
) -> None:
    track = add_track()
    send(client, alex, event(track, "a", at=1000, startedAt=sent))
    assert times(store) == [(1000, stored)]


@pytest.mark.parametrize("ident", ["a", "A-z_09", "x" * 64])
def test_good_ids(
    client: TestClient, alex: Headers, add_track: Callable[..., int], ident: str
) -> None:
    assert send(client, alex, event(add_track(), ident)) == [ident]


BAD = [
    {"id": ""},
    {"id": "x" * 65},
    {"id": "a b"},
    {"id": "a.b"},
    {"id": "é"},
    {"id": "a\n"},
    {"id": 5},
    {"id": None},
    {"trackId": "1"},
    {"trackId": 1.5},
    {"trackId": True},
    {"trackId": None},
    {"kind": "pause"},
    {"fraction": "0.5"},
    {"fraction": True},
    {"fraction": None},
    {"fraction": math.nan},
    {"fraction": math.inf},
    {"fraction": -math.inf},
    {"at": "1000"},
    {"at": None},
    {"at": math.nan},
    {"at": math.inf},
    {"startedAt": "800"},
    {"startedAt": True},
    {"startedAt": math.nan},
    {"startedAt": math.inf},
    {"startedAt": -math.inf},
]


@pytest.mark.parametrize("change", BAD, ids=repr)
def test_one_bad_shape_refuses_the_batch(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    store: Database,
    change: dict[str, object],
) -> None:
    track = add_track()
    batch = [event(track, "good"), {**event(track, "bad"), **change}]
    # json.dumps writes NaN and Infinity, which the client of the tests would refuse.
    response = client.post(
        "/api/events",
        content=json.dumps({"events": batch}),
        headers={**alex, "Content-Type": "application/json"},
    )
    assert response.status_code == 400, response.text
    assert response.json()["error"]["code"] == "bad_request"
    assert plays(store) == []


@pytest.mark.parametrize("field", ["id", "trackId", "kind", "fraction", "at"])
def test_every_field_is_required(client: TestClient, alex: Headers, field: str) -> None:
    one = event(1)
    del one[field]
    response = client.post("/api/events", json={"events": [one]}, headers=alex)
    assert response.status_code == 400


@pytest.mark.parametrize("body", ["", "[]", "{}", '{"events": {}}', "nonsense"])
def test_a_bad_body(client: TestClient, alex: Headers, body: str) -> None:
    response = client.post(
        "/api/events", content=body, headers={**alex, "Content-Type": "application/json"}
    )
    assert response.status_code == 400


def test_at_most_200_events(
    client: TestClient, alex: Headers, add_track: Callable[..., int]
) -> None:
    track = add_track()
    batch = [event(track, f"e{n}") for n in range(201)]
    response = client.post("/api/events", json={"events": batch}, headers=alex)
    assert response.status_code == 400
    assert len(send(client, alex, *batch[:200])) == 200
    assert send(client, alex) == []


def test_events_need_a_profile(client: TestClient) -> None:
    response = client.post("/api/events", json={"events": []})
    assert response.json()["error"]["code"] == "bad_profile"


def test_profiles_do_not_affect_each_other(
    client: TestClient,
    alex: Headers,
    add_profile: Callable[[str], int],
    add_track: Callable[..., int],
    stats_of: StatsOf,
    store: Database,
) -> None:
    sam = {"X-Fig-Profile": str(add_profile("Sam"))}
    track = add_track()
    send(client, alex, event(track))
    client.put(f"/api/tracks/{track}/rating", json={"rating": 8}, headers=alex)
    assert stats_of(sam, track) == NOTHING
    before = stats_of(alex, track)
    # The same id means another event for another profile.
    send(client, sam, event(track, kind="skip", fraction=0.0))
    client.put(f"/api/tracks/{track}/rating", json={"rating": 2}, headers=sam)
    assert stats_of(alex, track) == before
    assert stats_of(sam, track)["skipCount"] == 1
    assert stats_of(sam, track)["rating"] == 2


def test_deleting_a_profile_removes_its_history(
    client: TestClient,
    alex: Headers,
    add_profile: Callable[[str], int],
    add_track: Callable[..., int],
    store: Database,
) -> None:
    sam = {"X-Fig-Profile": str(add_profile("Sam"))}
    track = add_track()
    send(client, alex, event(track))
    send(client, sam, event(track))
    with store.write() as conn:
        conn.execute("DELETE FROM profiles WHERE id = ?", (int(alex["X-Fig-Profile"]),))
    with store.read() as conn:
        for table in ("stats", "plays"):
            owners = [r[0] for r in conn.execute(f"SELECT profile_id FROM {table}")]  # noqa: S608
            assert owners == [int(sam["X-Fig-Profile"])], table


def test_stats_columns(store: Database) -> None:
    with store.read() as conn:
        rows = conn.execute("SELECT * FROM pragma_table_info('stats')")
        found = {r["name"]: (r["type"], r["notnull"], r["dflt_value"], r["pk"]) for r in rows}
    assert found == {
        "profile_id": ("INTEGER", 1, None, 1),
        "track_id": ("INTEGER", 1, None, 2),
        "play_count": ("INTEGER", 1, "0", 0),
        "skip_count": ("INTEGER", 1, "0", 0),
        "score": ("REAL", 0, None, 0),
        "rating": ("INTEGER", 0, None, 0),
        "first_played": ("INTEGER", 0, None, 0),
        "last_played": ("INTEGER", 0, None, 0),
    }


@pytest.mark.parametrize("rating", [0, 7, 10, None])
def test_rating(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    stats_of: StatsOf,
    rating: int | None,
) -> None:
    track = add_track()
    send(client, alex, event(track))
    client.put(f"/api/tracks/{track}/rating", json={"rating": 3}, headers=alex)
    response = client.put(f"/api/tracks/{track}/rating", json={"rating": rating}, headers=alex)
    assert response.status_code == 200
    stats = stats_of(alex, track)
    assert response.json() == stats
    assert (stats["rating"], stats["score"], stats["playCount"]) == (rating, 50.0, 1)


def test_rating_an_unplayed_track_gives_no_score(
    client: TestClient, alex: Headers, add_track: Callable[..., int], stats_of: StatsOf
) -> None:
    track = add_track()
    client.put(f"/api/tracks/{track}/rating", json={"rating": 9}, headers=alex)
    assert stats_of(alex, track) == {**NOTHING, "rating": 9}
    send(client, alex, event(track))
    assert stats_of(alex, track)["score"] == 50.0
    assert stats_of(alex, track)["rating"] == 9


@pytest.mark.parametrize(
    "body", [{}, {"rating": -1}, {"rating": 11}, {"rating": 2.5}, {"rating": "3"}, {"rating": True}]
)
def test_bad_ratings(
    client: TestClient,
    alex: Headers,
    add_track: Callable[..., int],
    stats_of: StatsOf,
    body: dict[str, object],
) -> None:
    track = add_track()
    response = client.put(f"/api/tracks/{track}/rating", json=body, headers=alex)
    assert response.status_code == 400
    assert stats_of(alex, track) == NOTHING


@pytest.mark.parametrize("track", ["999", "x", "-1", "9" * 30, "9" * 5000])
def test_rating_an_unknown_track(client: TestClient, alex: Headers, track: str) -> None:
    response = client.put(f"/api/tracks/{track}/rating", json={"rating": 1}, headers=alex)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
