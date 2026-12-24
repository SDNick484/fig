"""Saved playlists."""

import json
import sqlite3
import threading
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fig import playlists
from fig.db import Database, migrate
from tests.factories import make_profile, make_track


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
        return [make_track(conn) for _ in range(3)]


def create(
    client: TestClient, who: dict[str, str], name: str = "Mix", ids: list[int] | None = None
) -> int:
    reply = client.post("/api/playlists", json={"name": name, "trackIds": ids or []}, headers=who)
    assert reply.status_code == 200, reply.text
    new_id: int = reply.json()["id"]
    return new_id


def make_smart(database: Database, who: dict[str, str], name: str = "Smart") -> int:
    with database.write() as conn:
        return playlists.create(
            conn, int(who["X-Fig-Profile"]), name, rules={"match": "everything"}
        )


def read(client: TestClient, who: dict[str, str], playlist_id: int) -> dict[str, object]:
    reply = client.get(f"/api/playlists/{playlist_id}", headers=who)
    assert reply.status_code == 200, reply.text
    body: dict[str, object] = reply.json()
    return body


def names(client: TestClient, who: dict[str, str]) -> list[str]:
    reply = client.get("/api/playlists", headers=who)
    return [entry["name"] for entry in reply.json()["playlists"]]


def test_create_list_and_read(client: TestClient, alex: dict[str, str], tracks: list[int]) -> None:
    a, b, c = tracks
    reply = client.post(
        "/api/playlists", json={"name": "  Mix  ", "trackIds": [c, a, c, b]}, headers=alex
    )
    assert reply.status_code == 200
    playlist_id = reply.json()["id"]
    assert reply.json() == {"id": playlist_id, "revision": 1}
    assert client.get("/api/playlists", headers=alex).json() == {
        "playlists": [
            {"id": playlist_id, "name": "Mix", "kind": "static", "revision": 1, "trackCount": 4}
        ]
    }
    # The same track twice, in the order given.
    assert read(client, alex, playlist_id) == {
        "id": playlist_id,
        "name": "Mix",
        "kind": "static",
        "revision": 1,
        "trackIds": [c, a, c, b],
    }


def test_two_playlists_may_share_a_name(client: TestClient, alex: dict[str, str]) -> None:
    assert create(client, alex, "Mix") != create(client, alex, "Mix")
    assert names(client, alex) == ["Mix", "Mix"]


@pytest.mark.parametrize("name", ["", "   ", "x" * 201, 7, None, "\ud800"])
def test_bad_names_are_refused(client: TestClient, alex: dict[str, str], name: object) -> None:
    headers = {**alex, "Content-Type": "application/json"}
    body = json.dumps({"name": name, "trackIds": []})
    assert client.post("/api/playlists", content=body, headers=headers).status_code == 400
    playlist_id = create(client, alex)
    if name is not None:
        reply = client.patch(
            f"/api/playlists/{playlist_id}", content=json.dumps({"name": name}), headers=headers
        )
        assert reply.status_code == 400
    assert names(client, alex) == ["Mix"]


def test_a_name_of_200_characters_after_trimming(client: TestClient, alex: dict[str, str]) -> None:
    create(client, alex, " " + "x" * 200 + " ")
    assert names(client, alex) == ["x" * 200]


def test_save_replaces_and_counts_revisions(
    client: TestClient, alex: dict[str, str], tracks: list[int]
) -> None:
    a, b, c = tracks
    playlist_id = create(client, alex, ids=[a])
    url = f"/api/playlists/{playlist_id}"
    reply = client.put(url, json={"trackIds": [b, c], "baseRevision": 1}, headers=alex)
    assert reply.status_code == 200
    assert reply.json() == {"revision": 2}
    assert read(client, alex, playlist_id)["trackIds"] == [b, c]


def test_a_stale_revision_is_refused_until_forced(
    client: TestClient, alex: dict[str, str], tracks: list[int]
) -> None:
    a, b, c = tracks
    playlist_id = create(client, alex, ids=[a])
    url = f"/api/playlists/{playlist_id}"
    client.put(url, json={"trackIds": [b], "baseRevision": 1}, headers=alex)

    stale = client.put(url, json={"trackIds": [c], "baseRevision": 1}, headers=alex)
    assert stale.status_code == 409
    assert stale.json()["error"]["code"] == "stale_revision"
    assert stale.json()["revision"] == 2
    assert read(client, alex, playlist_id)["trackIds"] == [b]

    forced = client.put(url, json={"trackIds": [c], "baseRevision": 1, "force": True}, headers=alex)
    assert forced.json() == {"revision": 3}
    assert read(client, alex, playlist_id)["trackIds"] == [c]


def test_two_writers_with_one_base_revision(
    client: TestClient, alex: dict[str, str], tracks: list[int]
) -> None:
    a, b, c = tracks
    playlist_id = create(client, alex, ids=[a])
    url = f"/api/playlists/{playlist_id}"
    for revision in range(1, 11):
        together = threading.Barrier(2)
        results: dict[int, int] = {}

        def save(
            track: int, revision: int, together: threading.Barrier, results: dict[int, int]
        ) -> None:
            together.wait(timeout=10)
            body = {"trackIds": [track], "baseRevision": revision}
            results[track] = client.put(url, json=body, headers=alex).status_code

        threads = [
            threading.Thread(target=save, args=(track, revision, together, results))
            for track in (b, c)
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)
        assert sorted(results.values()) == [200, 409]
        winner = next(track for track, status in results.items() if status == 200)
        saved = read(client, alex, playlist_id)
        assert saved["revision"] == revision + 1
        assert saved["trackIds"] == [winner]


@pytest.mark.parametrize("unknown", [999_999, 0, -1, 2**63, 10**30])
def test_an_unknown_track_changes_nothing(
    client: TestClient, alex: dict[str, str], tracks: list[int], unknown: int
) -> None:
    a, b, _ = tracks
    reply = client.post(
        "/api/playlists", json={"name": "New", "trackIds": [a, unknown]}, headers=alex
    )
    assert reply.status_code == 400
    assert reply.json()["error"]["code"] == "unknown_track"
    assert names(client, alex) == []

    playlist_id = create(client, alex, ids=[a])
    url = f"/api/playlists/{playlist_id}"
    reply = client.put(url, json={"trackIds": [b, unknown], "baseRevision": 1}, headers=alex)
    assert reply.status_code == 400
    assert read(client, alex, playlist_id)["trackIds"] == [a]
    assert read(client, alex, playlist_id)["revision"] == 1


@pytest.mark.parametrize("bad", ["1", 1.0, True, None])
def test_track_ids_must_be_integers(
    client: TestClient, alex: dict[str, str], tracks: list[int], bad: object
) -> None:
    reply = client.post("/api/playlists", json={"name": "Mix", "trackIds": [bad]}, headers=alex)
    assert reply.status_code == 400


def test_the_limit_is_10000_tracks(
    client: TestClient, alex: dict[str, str], tracks: list[int]
) -> None:
    most = [tracks[0]] * 10_000
    playlist_id = create(client, alex, ids=most)
    assert read(client, alex, playlist_id)["trackIds"] == most

    over = [*most, tracks[0]]
    reply = client.post("/api/playlists", json={"name": "Over", "trackIds": over}, headers=alex)
    assert reply.status_code == 400
    url = f"/api/playlists/{playlist_id}"
    reply = client.put(url, json={"trackIds": over, "baseRevision": 1}, headers=alex)
    assert reply.status_code == 400
    assert names(client, alex) == ["Mix"]


def test_replacing_10000_items_is_quick(db: Database) -> None:
    with db.write() as conn:
        profile = make_profile(conn)
        ids = [make_track(conn) for _ in range(100)] * 100
        playlist_id = playlists.create(conn, profile, "Big", track_ids=ids)
    started = time.perf_counter()
    with db.write() as conn:
        playlists.replace(conn, profile, playlist_id, ids[::-1], base_revision=1)
    assert time.perf_counter() - started < 1.0


def test_a_failed_save_keeps_the_old_contents(
    client: TestClient, database: Database, alex: dict[str, str], tracks: list[int]
) -> None:
    a, b, c = tracks
    playlist_id = create(client, alex, ids=[a, b])
    with database.write() as conn:
        conn.execute(
            "CREATE TRIGGER refuse BEFORE INSERT ON playlist_items WHEN NEW.position = 1"
            " BEGIN SELECT RAISE(ABORT, 'refused'); END"
        )
    with pytest.raises(sqlite3.IntegrityError), database.write() as conn:
        playlists.replace(conn, int(alex["X-Fig-Profile"]), playlist_id, [c, c], base_revision=1)
    saved = read(client, alex, playlist_id)
    assert saved["trackIds"] == [a, b]
    assert saved["revision"] == 1


def test_missing_tracks_stay(
    client: TestClient, database: Database, alex: dict[str, str], tracks: list[int]
) -> None:
    a, b, _ = tracks
    playlist_id = create(client, alex, ids=[a, b])
    with database.write() as conn:
        conn.execute("UPDATE tracks SET missing_since = 1 WHERE id = ?", (a,))
    assert read(client, alex, playlist_id)["trackIds"] == [a, b]
    assert client.get("/api/playlists", headers=alex).json()["playlists"][0]["trackCount"] == 2
    # A missing track is still a track, so it can be saved again.
    url = f"/api/playlists/{playlist_id}"
    reply = client.put(url, json={"trackIds": [b, a], "baseRevision": 1}, headers=alex)
    assert reply.status_code == 200


@pytest.mark.parametrize("target", ["other", "none", "huge"])
def test_only_your_own_playlists(
    client: TestClient,
    alex: dict[str, str],
    sam: dict[str, str],
    tracks: list[int],
    target: str,
) -> None:
    theirs = create(client, sam, "Theirs", ids=[tracks[0]])
    playlist_id = {"other": theirs, "none": theirs + 100, "huge": 10**30}[target]
    url = f"/api/playlists/{playlist_id}"
    replies = [
        client.get(url, headers=alex),
        client.put(url, json={"trackIds": [], "baseRevision": 1, "force": True}, headers=alex),
        client.patch(url, json={"name": "Mine"}, headers=alex),
        client.patch(url, json={"position": 0}, headers=alex),
        client.delete(url, headers=alex),
    ]
    assert [reply.status_code for reply in replies] == [404] * 5
    assert names(client, alex) == []
    assert read(client, sam, theirs)["trackIds"] == [tracks[0]]
    assert names(client, sam) == ["Theirs"]


def test_a_profile_is_required(client: TestClient) -> None:
    assert client.get("/api/playlists").status_code == 400
    assert client.post("/api/playlists", json={"name": "Mix", "trackIds": []}).status_code == 400


@pytest.mark.parametrize(
    ("moved", "position", "expected"),
    [
        ("c", 0, "cab"),
        ("a", 2, "bca"),
        ("a", 99, "bca"),
        ("b", 10**30, "acb"),
        ("b", 1, "abc"),
    ],
)
def test_moving_renumbers_the_others(
    client: TestClient,
    database: Database,
    alex: dict[str, str],
    sam: dict[str, str],
    moved: str,
    position: int,
    expected: str,
) -> None:
    create(client, sam, "x")
    ids = {name: create(client, alex, name) for name in "abc"}
    reply = client.patch(f"/api/playlists/{ids[moved]}", json={"position": position}, headers=alex)
    assert reply.status_code == 204
    assert "".join(names(client, alex)) == expected
    assert positions(database, alex) == [0, 1, 2]
    assert positions(database, sam) == [0]
    assert read(client, alex, ids[moved])["revision"] == 1


def positions(database: Database, who: dict[str, str]) -> list[int]:
    with database.read() as conn:
        rows = conn.execute(
            "SELECT position FROM playlists WHERE profile_id = ? ORDER BY position",
            (who["X-Fig-Profile"],),
        )
        return [row["position"] for row in rows]


def test_a_negative_position_is_refused(client: TestClient, alex: dict[str, str]) -> None:
    playlist_id = create(client, alex)
    reply = client.patch(f"/api/playlists/{playlist_id}", json={"position": -1}, headers=alex)
    assert reply.status_code == 400


def test_rename_and_move_at_once_keep_the_revision(
    client: TestClient, alex: dict[str, str], tracks: list[int]
) -> None:
    create(client, alex, "a")
    second = create(client, alex, "b", ids=tracks)
    reply = client.patch(
        f"/api/playlists/{second}", json={"name": " z ", "position": 0}, headers=alex
    )
    assert reply.status_code == 204
    assert names(client, alex) == ["z", "a"]
    assert read(client, alex, second)["revision"] == 1
    assert read(client, alex, second)["trackIds"] == tracks


def test_delete(
    client: TestClient, database: Database, alex: dict[str, str], tracks: list[int]
) -> None:
    first = create(client, alex, "a", ids=tracks)
    create(client, alex, "b")
    create(client, alex, "c")
    assert client.delete(f"/api/playlists/{first}", headers=alex).status_code == 204
    assert client.get(f"/api/playlists/{first}", headers=alex).status_code == 404
    assert names(client, alex) == ["b", "c"]
    assert positions(database, alex) == [0, 1]
    with database.read() as conn:
        assert conn.execute("SELECT count(*) FROM playlist_items").fetchone()[0] == 0


def test_an_id_is_never_used_again(client: TestClient, alex: dict[str, str]) -> None:
    first = create(client, alex)
    client.delete(f"/api/playlists/{first}", headers=alex)
    assert create(client, alex) > first


def test_smart_playlists(
    client: TestClient, database: Database, alex: dict[str, str], tracks: list[int]
) -> None:
    playlist_id = make_smart(database, alex)
    url = f"/api/playlists/{playlist_id}"
    assert read(client, alex, playlist_id) == {
        "id": playlist_id,
        "name": "Smart",
        "kind": "smart",
        "revision": 1,
        "trackIds": [],
    }
    for force in (False, True):
        reply = client.put(
            url, json={"trackIds": tracks, "baseRevision": 1, "force": force}, headers=alex
        )
        assert reply.status_code == 400
        assert reply.json()["error"]["code"] == "smart_playlist"
    assert client.patch(url, json={"name": "Renamed"}, headers=alex).status_code == 204
    assert names(client, alex) == ["Renamed"]
    assert client.delete(url, headers=alex).status_code == 204
    assert names(client, alex) == []


def test_deleting_a_profile_removes_its_playlists(db: Database) -> None:
    with db.write() as conn:
        alex = make_profile(conn, "Alex")
        sam = make_profile(conn, "Sam")
        track = make_track(conn)
        playlists.create(conn, alex, "Mine", track_ids=[track])
        playlists.create(conn, sam, "Theirs", track_ids=[track])
        conn.execute("INSERT INTO smart_defaults (profile_id) VALUES (?)", (alex,))
    with db.write() as conn:
        conn.execute("DELETE FROM profiles WHERE id = ?", (alex,))
    with db.read() as conn:
        assert [r["name"] for r in conn.execute("SELECT name FROM playlists")] == ["Theirs"]
        assert conn.execute("SELECT count(*) FROM playlist_items").fetchone()[0] == 1
        assert conn.execute("SELECT count(*) FROM smart_defaults").fetchone()[0] == 0


def test_smart_defaults_are_remembered_after_deletion(db: Database) -> None:
    """Task 13 adds the defaults only for a profile without a row here."""
    with db.write() as conn:
        profile = make_profile(conn)
        conn.execute("INSERT INTO smart_defaults (profile_id) VALUES (?)", (profile,))
        playlist_id = playlists.create(conn, profile, "Newest", rules={"match": "everything"})
        playlists.delete(conn, profile, playlist_id)
    with db.read() as conn:
        assert conn.execute("SELECT profile_id FROM smart_defaults").fetchone()[0] == profile


def test_the_schema_ties_rules_to_the_kind(db: Database) -> None:
    with db.write() as conn:
        profile = make_profile(conn)
    insert = (
        "INSERT INTO playlists (profile_id, name, position, kind, rules, created_at, updated_at)"
        " VALUES (?, 'x', 0, ?, ?, 0, 0)"
    )
    for kind, rules in [("static", "{}"), ("smart", None), ("other", None), ("smart", "no")]:
        with pytest.raises(sqlite3.IntegrityError), db.write() as conn:
            conn.execute(insert, (profile, kind, rules))


def test_the_migration_applies_to_an_existing_database(tmp_path: Path) -> None:
    database = Database(tmp_path / "fig.db")
    assert "0004_playlists.sql" in migrate(database)
    assert migrate(database) == []
