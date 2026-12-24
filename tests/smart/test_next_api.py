"""POST /api/smart/{id}/next."""

import pytest
from fastapi.testclient import TestClient

from fig.db import Database
from tests.factories import make_profile, make_track
from tests.smart.helpers import rules

EVERYTHING = rules(match="everything")


@pytest.fixture
def database(client: TestClient) -> Database:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    return db


def person(database: Database, name: str) -> dict[str, str]:
    with database.write() as conn:
        return {"X-Fig-Profile": str(make_profile(conn, name))}


def create(client: TestClient, who: dict[str, str], raw: object = EVERYTHING) -> int:
    reply = client.post("/api/smart", json={"name": "Mix", "rules": raw}, headers=who)
    assert reply.status_code == 201, reply.text
    new_id: int = reply.json()["id"]
    return new_id


def body(**changes: object) -> dict[str, object]:
    return {"count": 15, "upcoming": [], "recent": [], **changes}


def test_next(client: TestClient, database: Database) -> None:
    alex = person(database, "Alex")
    with database.write() as conn:
        a, b, c = (make_track(conn, title=title) for title in "abc")
    url = f"/api/smart/{create(client, alex)}/next"
    reply = client.post(url, json=body(upcoming=[a], recent=[b]), headers=alex)
    assert reply.status_code == 200, reply.text
    assert reply.json() == {"trackIds": [c, b]}


@pytest.mark.parametrize(
    "bad",
    [
        {"count": 0},
        {"count": 51},
        {"count": "5"},
        {"recent": [1] * 1001},
        {"recent": ["1"]},
        {"upcoming": [1.5]},
    ],
)
def test_refused(client: TestClient, database: Database, bad: dict[str, object]) -> None:
    alex = person(database, "Alex")
    url = f"/api/smart/{create(client, alex)}/next"
    reply = client.post(url, json=body(**bad), headers=alex)
    assert reply.status_code == 400
    assert reply.json()["error"]["code"] == "bad_request"


def test_the_most_that_is_accepted(client: TestClient, database: Database) -> None:
    alex = person(database, "Alex")
    url = f"/api/smart/{create(client, alex)}/next"
    reply = client.post(url, json=body(count=50, recent=[1] * 1000), headers=alex)
    assert reply.json() == {"trackIds": []}


def test_gone(client: TestClient, database: Database) -> None:
    alex, sam = person(database, "Alex"), person(database, "Sam")
    smart = create(client, alex)
    plain = {"name": "Plain", "trackIds": []}
    saved = client.post("/api/playlists", json=plain, headers=alex).json()["id"]
    for playlist_id, who in ((smart, sam), (saved, alex), (999, alex)):
        reply = client.post(f"/api/smart/{playlist_id}/next", json=body(), headers=who)
        assert reply.status_code == 404
    assert client.delete(f"/api/playlists/{smart}", headers=alex).is_success
    reply = client.post(f"/api/smart/{smart}/next", json=body(), headers=alex)
    assert reply.status_code == 404
