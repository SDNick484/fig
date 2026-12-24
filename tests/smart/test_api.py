"""The /api/smart routes."""

from typing import Any

import pytest
from fastapi.testclient import TestClient

from fig.db import Database
from tests.factories import make_profile, make_track
from tests.smart.helpers import rules


@pytest.fixture
def database(client: TestClient) -> Database:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    return db


@pytest.fixture
def alex(database: Database) -> dict[str, str]:
    with database.write() as conn:
        return {"X-Fig-Profile": str(make_profile(conn, "Alex"))}


@pytest.fixture
def sam(database: Database) -> dict[str, str]:
    with database.write() as conn:
        return {"X-Fig-Profile": str(make_profile(conn, "Sam"))}


@pytest.fixture
def tracks(database: Database) -> list[int]:
    with database.write() as conn:
        return [make_track(conn, title=f"Song {n:02}") for n in range(15)]


EVERYTHING = rules(match="everything")


def create(client: TestClient, who: dict[str, str], raw: object = EVERYTHING) -> int:
    reply = client.post("/api/smart", json={"name": " Mix ", "rules": raw}, headers=who)
    assert reply.status_code == 201, reply.text
    body = reply.json()
    assert body == {"id": body["id"], "revision": 1}
    new_id: int = body["id"]
    return new_id


def test_create_read_and_tracks(
    client: TestClient, alex: dict[str, str], tracks: list[int]
) -> None:
    raw = rules(("title", "contains", "song 1"), limit=3)
    smart = create(client, alex, raw)
    assert client.get(f"/api/smart/{smart}", headers=alex).json() == {
        "id": smart,
        "name": "Mix",
        "revision": 1,
        "rules": raw | {"terms": [{"field": "title", "op": "contains", "value": "song 1"}]},
    }
    reply = client.get(f"/api/smart/{smart}/tracks", headers=alex)
    assert reply.json() == {"trackIds": tracks[10:13]}
    listed = client.get("/api/playlists", headers=alex).json()["playlists"]
    assert listed == [{"id": smart, "name": "Mix", "kind": "smart", "revision": 1, "trackCount": 0}]


def test_preview(client: TestClient, alex: dict[str, str], tracks: list[int]) -> None:
    reply = client.post("/api/smart/preview", json={"rules": EVERYTHING}, headers=alex)
    assert reply.status_code == 200, reply.text
    body = reply.json()
    assert body["count"] == 15
    assert [t["id"] for t in body["tracks"]] == tracks[:10]
    assert body["tracks"][0]["albumArtist"] == ""
    assert body["tracks"][0]["stats"]["playCount"] == 0
    limited = rules(match="everything", limit=4)
    body = client.post("/api/smart/preview", json={"rules": limited}, headers=alex).json()
    assert (body["count"], len(body["tracks"])) == (4, 4)


def test_save(client: TestClient, alex: dict[str, str]) -> None:
    smart = create(client, alex)
    url = f"/api/smart/{smart}"
    changed = rules(("year", "greater", 1990))
    reply = client.put(url, json={"rules": changed, "baseRevision": 1}, headers=alex)
    assert reply.json() == {"revision": 2}
    body = client.get(url, headers=alex).json()
    assert (body["name"], body["rules"]["terms"][0]["value"]) == ("Mix", 1990)
    reply = client.put(url, json={"name": "New", "rules": changed, "baseRevision": 2}, headers=alex)
    assert reply.json() == {"revision": 3}
    assert client.get(url, headers=alex).json()["name"] == "New"


def test_a_stale_save_is_refused_as_a_playlist_is(client: TestClient, alex: dict[str, str]) -> None:
    smart = create(client, alex)
    body = {"name": "Late", "rules": rules(("title", "empty")), "baseRevision": 0}
    reply = client.put(f"/api/smart/{smart}", json=body, headers=alex)
    assert reply.status_code == 409
    assert reply.json() == {
        "error": {"code": "stale_revision", "message": reply.json()["error"]["message"]},
        "revision": 1,
    }
    kept = client.get(f"/api/smart/{smart}", headers=alex).json()
    assert (kept["name"], kept["rules"]["match"]) == ("Mix", "everything")


@pytest.mark.parametrize(
    ("raw", "term"),
    [(rules(("title", "empty"), ("year", "contains", "a")), 1), (rules(), None), ("no", None)],
)
def test_a_refused_rule(
    client: TestClient, alex: dict[str, str], raw: object, term: int | None
) -> None:
    smart = create(client, alex)
    requests: list[tuple[str, str, dict[str, Any]]] = [
        ("POST", "/api/smart", {"name": "Mix", "rules": raw}),
        ("POST", "/api/smart/preview", {"rules": raw}),
        ("PUT", f"/api/smart/{smart}", {"rules": raw, "baseRevision": 1}),
    ]
    for method, url, body in requests:
        reply = client.request(method, url, json=body, headers=alex)
        assert reply.status_code == 400, reply.text
        answer = reply.json()
        assert answer["error"]["code"] == "bad_rule"
        assert answer["error"]["message"]
        assert answer["term"] == term
    assert len(client.get("/api/playlists", headers=alex).json()["playlists"]) == 1


def test_numbers_that_json_should_not_hold(client: TestClient, alex: dict[str, str]) -> None:
    for number in ("NaN", "Infinity", "1e999"):
        content = (
            '{"rules":{"match":"all","sort":"random","limit":null,'
            f'"terms":[{{"field":"year","op":"equals","value":{number}}}]}}}}'
        )
        headers = {**alex, "Content-Type": "application/json"}
        reply = client.post("/api/smart/preview", content=content, headers=headers)
        assert (reply.status_code, reply.json()["term"]) == (400, 0), reply.text


def test_another_profiles_smart_playlist_is_not_there(
    client: TestClient, alex: dict[str, str], sam: dict[str, str]
) -> None:
    smart = create(client, alex)
    static = client.post("/api/playlists", json={"name": "S", "trackIds": []}, headers=alex)
    body = {"rules": EVERYTHING, "baseRevision": 1}
    for who, number in ((sam, smart), (alex, static.json()["id"]), (alex, 2**70)):
        url = f"/api/smart/{number}"
        for reply in (
            client.get(url, headers=who),
            client.get(f"{url}/tracks", headers=who),
            client.put(url, json=body, headers=who),
        ):
            assert (reply.status_code, reply.json()["error"]["code"]) == (404, "not_found")


def test_a_profile_is_needed(client: TestClient) -> None:
    reply = client.post("/api/smart/preview", json={"rules": EVERYTHING})
    assert reply.json()["error"]["code"] == "bad_profile"
