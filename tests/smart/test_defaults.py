"""The smart playlists every profile starts with."""

from fastapi.testclient import TestClient

from fig import playlists
from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.smart.defaults import DEFAULTS, ensure_defaults
from fig.smart.rules import parse_rules
from tests.factories import make_profile
from tests.smart.helpers import Library

NAMES = ["Favorite tracks", "Most played", "Never played", "Last played", "Newest tracks"]


def names(db: Database, profile: int) -> list[str]:
    with db.read() as conn:
        return [row["name"] for row in playlists.list_for(conn, profile)]


def test_each_default_is_valid_and_holds_50_tracks() -> None:
    assert [name for name, _ in DEFAULTS] == NAMES
    for _, raw in DEFAULTS:
        assert parse_rules(raw).to_json() == raw
        assert raw["limit"] == 50


def test_what_the_defaults_find(lib: Library) -> None:
    new = lib.track(added_at=300)
    liked = lib.track(added_at=100)
    loved = lib.track(added_at=200)
    lib.stats(liked, play_count=5, score=60.0, last_played=20)
    lib.stats(loved, play_count=2, score=90.0, last_played=10)
    found = {name: lib.find(raw, seed=1) for name, raw in DEFAULTS}
    assert found == {
        "Favorite tracks": [loved, liked],
        "Most played": [liked, loved],
        "Never played": [new],
        "Last played": [liked, loved],
        "Newest tracks": [new, loved, liked],
    }


def test_added_once_and_a_deleted_one_stays_deleted(db: Database) -> None:
    with db.write() as conn:
        profile = make_profile(conn)
        ensure_defaults(conn, profile)
    assert names(db, profile) == NAMES
    with db.write() as conn:
        playlists.delete(conn, profile, playlists.list_for(conn, profile)[0]["id"])
        ensure_defaults(conn, profile)
    assert names(db, profile) == NAMES[1:]


def test_profiles_that_exist_get_them_at_the_next_start(db: Database, settings: Settings) -> None:
    with db.write() as conn:
        alex, sam = make_profile(conn, "Alex"), make_profile(conn, "Sam")
    create_app(settings)
    assert names(db, alex) == NAMES
    assert names(db, sam) == NAMES
    create_app(settings)
    assert names(db, alex) == NAMES


def test_they_are_listed_as_smart(client: TestClient, settings: Settings) -> None:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    with db.write() as conn:
        profile = make_profile(conn)
        ensure_defaults(conn, profile)
    reply = client.get("/api/playlists", headers={"X-Fig-Profile": str(profile)})
    listed = reply.json()["playlists"]
    assert [(p["name"], p["kind"]) for p in listed] == [(name, "smart") for name in NAMES]


def test_a_new_profile_has_them_at_once(client: TestClient) -> None:
    made = client.post("/api/profiles", json={"name": "Alex", "color": "#4f9a94"})
    assert made.status_code == 201
    reply = client.get("/api/playlists", headers={"X-Fig-Profile": str(made.json()["id"])})
    assert [playlist["name"] for playlist in reply.json()["playlists"]] == NAMES
