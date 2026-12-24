"""POST /api/search."""

import time
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.factories import make_profile, make_track

DAY = 86_400


@pytest.fixture
def who(app: FastAPI) -> dict[str, str]:
    with app.state.db.write() as conn:
        return {"X-Fig-Profile": str(make_profile(conn, "Alex"))}


def add(app: FastAPI, who: dict[str, str], rows: list[dict[str, object]]) -> Iterator[int]:
    """Tracks, each with the statistics given as rating, plays, and last (a time)."""
    with app.state.db.write() as conn:
        for row in rows:
            tags = {k: v for k, v in row.items() if k not in ("rating", "plays", "last")}
            track = make_track(conn, **tags)
            conn.execute(
                "INSERT INTO stats (profile_id, track_id, rating, play_count, last_played)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    who["X-Fig-Profile"],
                    track,
                    row.get("rating"),
                    row.get("plays", 0),
                    row.get("last"),
                ),
            )
            yield track


def search(client: TestClient, who: dict[str, str], **body: object) -> dict:
    reply = client.post("/api/search", json={"limit": 200, "offset": 0, **body}, headers=who)
    assert reply.status_code == 200, reply.text
    return reply.json()


def found(body: dict) -> list[int]:
    return [track["id"] for track in body["tracks"]]


def test_rated_four_or_more_and_not_played_for_a_year(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    now = int(time.time())
    old, never, _lately, _low = add(
        app,
        who,
        [
            {"rating": 8, "last": now - 400 * DAY},
            {"rating": 10},
            {"rating": 10, "last": now - 10 * DAY},
            {"rating": 7, "last": now - 400 * DAY},
        ],
    )
    rules = {
        "match": "all",
        "terms": [
            {"field": "rating", "op": "greater", "value": 7},
            {"field": "lastPlayed", "op": "notInLast", "value": 1, "value2": "years"},
        ],
        "sort": {"field": "rating", "descending": True},
        "limit": None,
    }
    body = search(client, who, rules=rules)
    assert (body["total"], found(body)) == (2, [never, old])
    assert body["tracks"][0]["stats"]["rating"] == 10


def test_the_filter_text(client: TestClient, app: FastAPI, who: dict[str, str]) -> None:
    b2, a1, b1, _gone, _other = add(
        app,
        who,
        [
            {"artist": "Caf\u00e9", "album": "B", "track_no": 2},
            {"artist": "cafe", "album": "A", "track_no": 1},
            {"artist": "Caf\u00e9", "album": "B", "track_no": 1},
            {"artist": "Cafe", "album": "A", "missing_since": 5},
            {"artist": "Tea"},
        ],
    )
    body = search(client, who, filter="artist:cafe")
    assert (body["total"], found(body)) == (3, [a1, b1, b2])
    # Without a filter and without rules, every track that is there.
    assert search(client, who)["total"] == 4
    newest = search(client, who, filter="cafe", sort={"field": "trackNo", "descending": True})
    assert found(newest) == [b2, a1, b1]


def test_paging_counts_before_the_limit_and_keeps_equal_rows_in_place(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    ids = list(add(app, who, [{"plays": 3, "artist": "Same", "album": "Same"}] * 25))
    by_plays = {"field": "playCount", "descending": True}
    for body in (
        {},
        {"filter": "same", "sort": by_plays},
        {"rules": {"match": "everything", "sort": by_plays, "limit": None}},
        {"rules": {"match": "everything", "sort": "random", "limit": None}},
    ):
        seen: list[int] = []
        for offset in range(0, 30, 7):
            page = search(client, who, **body, limit=7, offset=offset)
            assert page["total"] == 25
            seen += found(page)
        assert sorted(seen) == ids, body


def test_the_limit_of_the_rules_and_a_sort_beside_them(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    low, high, middle = add(app, who, [{"plays": 1}, {"plays": 9}, {"plays": 5}])
    rules = {"match": "everything", "sort": {"field": "playCount", "descending": True}, "limit": 2}
    body = search(client, who, rules=rules, limit=1)
    assert (body["total"], found(body)) == (2, [high])
    turned = search(client, who, rules=rules, sort={"field": "playCount", "descending": False})
    assert found(turned) == [low, middle]


def test_statistics_and_rows_are_the_listeners_own(
    client: TestClient, app: FastAPI, who: dict[str, str]
) -> None:
    list(add(app, who, [{"rating": 10}]))
    with app.state.db.write() as conn:
        sam = {"X-Fig-Profile": str(make_profile(conn, "Sam"))}
    assert search(client, who, filter="rating:5")["total"] == 1
    assert search(client, sam, filter="rating:5")["total"] == 0


def test_bad_rules_are_answered_as_api_smart_answers_them(
    client: TestClient, who: dict[str, str]
) -> None:
    rules = {
        "match": "all",
        "terms": [{"field": "nothing", "op": "equals", "value": 1}],
        "sort": "random",
    }
    here = client.post("/api/search", json={"rules": rules, "limit": 1, "offset": 0}, headers=who)
    there = client.post("/api/smart/preview", json={"rules": rules}, headers=who)
    assert here.status_code == there.status_code == 400
    assert here.json() == there.json()
    assert here.json()["term"] == 0


@pytest.mark.parametrize(
    "body",
    [
        {"filter": "a", "rules": {"match": "everything", "sort": "random"}},
        {"limit": 0},
        {"limit": 201},
        {"offset": -1},
        {"sort": {"field": "nothing", "descending": True}},
        {"sort": {"field": "title"}},
        {"filter": 1},
    ],
)
def test_requests_that_are_refused(
    client: TestClient, who: dict[str, str], body: dict[str, object]
) -> None:
    reply = client.post("/api/search", json={"limit": 5, "offset": 0, **body}, headers=who)
    assert reply.status_code == 400, reply.text


def test_search_needs_a_profile(client: TestClient) -> None:
    reply = client.post("/api/search", json={"limit": 5, "offset": 0})
    assert (reply.status_code, reply.json()["error"]["code"]) == (400, "bad_profile")
