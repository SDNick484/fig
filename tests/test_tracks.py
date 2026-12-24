import re
import sqlite3
from collections.abc import Sequence
from dataclasses import fields
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fig.api.models import TrackModel, TrackStatsModel
from fig.db import Database
from fig.library.types import FileTags
from fig.tracks import track_models
from tests.factories import make_profile, make_track

TEXT_COLUMNS = {
    "path",
    "directory",
    "content_key",
    "read_error",
    "title",
    "artist",
    "album",
    "album_artist",
    "composer",
    "title_sort",
    "artist_sort",
    "album_sort",
    "album_artist_sort",
    "composer_sort",
    "genre",
    "genres",
    "comment",
    "effective_album_artist",
    "codec",
    "container",
    "mb_artist_id",
    "mb_album_artist_id",
    "mb_release_id",
    "mb_release_group_id",
    "mb_recording_id",
}
OPTIONAL_NUMBERS = {
    "missing_since",
    "track_no",
    "disc_no",
    "year",
    "original_year",
    "effective_original_year",
    "length_ms",
    "bitrate",
    "sample_rate",
    "bit_depth",
    "channels",
}
FLAGS = {"compilation_tag", "compilation_detected", "compilation_effective", "has_embedded_cover"}
REQUIRED = {"size", "mtime_ns", "added_at"}
SCANNER_SETS = {
    "path",
    "directory",
    "size",
    "mtime_ns",
    "content_key",
    "added_at",
    "missing_since",
    "read_error",
    "compilation_detected",
    "compilation_effective",
}
ZERO_STATS = {
    "playCount": 0,
    "skipCount": 0,
    "score": None,
    "rating": None,
    "firstPlayed": None,
    "lastPlayed": None,
}


def columns(db: Database, table: str) -> dict[str, sqlite3.Row]:
    with db.read() as conn:
        rows = conn.execute("SELECT * FROM pragma_table_info(?)", (table,))
        return {row["name"]: row for row in rows}


def indexed_first(db: Database, table: str) -> set[str]:
    """The columns that lead an index."""
    with db.read() as conn:
        rows = conn.execute(
            "SELECT i.name FROM pragma_index_list(?) l, pragma_index_info(l.name) i"
            " WHERE i.seqno = 0",
            (table,),
        )
        return {row["name"] for row in rows}


def test_tracks_columns(db: Database) -> None:
    found = columns(db, "tracks")
    assert set(found) == {"id"} | TEXT_COLUMNS | OPTIONAL_NUMBERS | FLAGS | REQUIRED
    for name in TEXT_COLUMNS:
        assert found[name]["type"] == "TEXT", name
        assert found[name]["notnull"], name
        if name != "path":
            assert found[name]["dflt_value"] == "''", name
    for name in OPTIONAL_NUMBERS:
        assert not found[name]["notnull"], name
        assert found[name]["dflt_value"] is None, name


def test_tracks_indexes(db: Database) -> None:
    grouping = {
        "artist",
        "album",
        "effective_album_artist",
        "year",
        "effective_original_year",
        "genre",
        "composer",
    }
    assert {"path", "directory", "content_key", "missing_since"} | grouping <= indexed_first(
        db, "tracks"
    )


def test_a_path_is_unique(db: Database) -> None:
    with pytest.raises(sqlite3.IntegrityError), db.write() as conn:
        make_track(conn, path="a.flac")
        make_track(conn, path="a.flac")


def test_profiles_table(db: Database) -> None:
    assert set(columns(db, "profiles")) == {
        "id",
        "name",
        "color",
        "email",
        "settings",
        "created_at",
    }
    with db.write() as conn:
        make_profile(conn, "Alex")
        make_profile(conn, "Sam")  # two without an email are fine
        row = conn.execute("SELECT email, settings FROM profiles").fetchone()
        assert (row["email"], row["settings"]) == (None, "{}")
        conn.execute("UPDATE profiles SET email = 'alex@example.com' WHERE name = 'Alex'")


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO profiles (name, created_at) VALUES ('aLEX', 0)",
        "INSERT INTO profiles (name, email, created_at) VALUES ('Sam', 'ALEX@example.com', 0)",
        "INSERT INTO profiles (name, settings, created_at) VALUES ('Sam', 'not json', 0)",
    ],
)
def test_profiles_refuse(db: Database, statement: str) -> None:
    with db.write() as conn:
        conn.execute(
            "INSERT INTO profiles (name, email, created_at) VALUES ('Alex', 'alex@example.com', 0)"
        )
    with pytest.raises(sqlite3.IntegrityError), db.write() as conn:
        conn.execute(statement)


def test_a_profile_id_is_never_reused(db: Database) -> None:
    with db.write() as conn:
        first = make_profile(conn)
        conn.execute("DELETE FROM profiles")
        assert make_profile(conn) > first


def test_file_tags_match_the_columns(db: Database) -> None:
    names = {field.name for field in fields(FileTags)}
    assert names == set(columns(db, "tracks")) - SCANNER_SETS - {"id"}
    empty = FileTags()
    for name in names:
        expected: object = "" if name in TEXT_COLUMNS else False if name in FLAGS else None
        assert getattr(empty, name) == expected, name


def test_factory_rows(db: Database) -> None:
    with db.write() as conn:
        first = make_track(conn, artist="Sam", year=1990, path="Band/Record/one.flac")
        second = make_track(
            conn,
            artist="Sam",
            album_artist="Band",
            year=1990,
            original_year=1970,
            compilation_tag=True,
        )
        third = make_track(
            conn,
            artist="Sam",
            effective_album_artist="Given",
            effective_original_year=1950,
            compilation_effective=True,
            directory="Elsewhere",
        )
        rows = {r["id"]: r for r in conn.execute("SELECT * FROM tracks")}
    assert len({r["path"] for r in rows.values()}) == 3
    one, two, three = rows[first], rows[second], rows[third]
    assert (one["directory"], two["directory"], three["directory"]) == (
        "Band/Record",
        "",
        "Elsewhere",
    )
    assert (one["effective_album_artist"], one["effective_original_year"]) == ("Sam", 1990)
    assert (two["effective_album_artist"], two["effective_original_year"]) == ("Band", 1970)
    assert (three["effective_album_artist"], three["effective_original_year"]) == ("Given", 1950)
    assert [r["compilation_effective"] for r in (one, two, three)] == [0, 1, 1]


def test_track_model_values(db: Database) -> None:
    with db.write() as conn:
        profile = make_profile(conn)
        full = make_track(
            conn,
            title="Song",
            artist="Sam",
            album_artist="Band",
            album="Record",
            year=2001,
            original_year=1999,
            genre="Rock",
            composer="Jordan",
            track_no=3,
            disc_no=1,
            length_ms=1234,
            codec="flac",
            bitrate=900,
        )
        bare = make_track(conn, title="", artist="Sam", year=2001, missing_since=5)
        conn.execute("UPDATE tracks SET effective_original_year = NULL WHERE id = ?", (bare,))
    with db.read() as conn:
        first, second = track_models(conn, [full, bare], profile)
    assert first.model_dump() == {
        "id": full,
        "title": "Song",
        "artist": "Sam",
        "albumArtist": "Band",
        "album": "Record",
        "year": 1999,
        "genre": "Rock",
        "composer": "Jordan",
        "trackNo": 3,
        "discNo": 1,
        "lengthMs": 1234,
        "codec": "flac",
        "bitrate": 900,
        "missing": False,
        "stats": ZERO_STATS,
    }
    assert (second.album_artist, second.year, second.missing) == ("Sam", 2001, True)
    assert (second.length_ms, second.track_no, second.bitrate) == (0, None, None)


def queries(db: Database, ids: Sequence[int], profile: int) -> tuple[list[int], int]:
    statements: list[str] = []
    with db.read() as conn:
        # Fails any query that binds one variable for each id.
        conn.setlimit(sqlite3.SQLITE_LIMIT_VARIABLE_NUMBER, 10)
        conn.set_trace_callback(statements.append)
        found = [track.id for track in track_models(conn, ids, profile)]
    return found, len(statements)


def test_track_models_order_and_cost(db: Database) -> None:
    with db.write() as conn:
        profile = make_profile(conn)
        ids = [make_track(conn) for _ in range(10_000)]
    asked = [ids[2], ids[0], 999_999, ids[2], -1, 2**70]
    found, few = queries(db, asked, profile)
    assert found == [ids[2], ids[0], ids[2]]
    found, many = queries(db, ids[::-1], profile)
    assert found == ids[::-1]
    assert many == few
    assert queries(db, [], profile)[0] == []


def interface_fields(name: str) -> set[str]:
    source = Path(__file__).parents[1] / "web" / "src" / "api" / "types.ts"
    text = re.sub(r"//.*", "", source.read_text(encoding="utf-8"))
    match = re.search(rf"interface {name} \{{([^{{}}]*)\}}", text)
    assert match is not None
    return set(re.findall(r"(\w+)\??\s*:", match[1]))


@pytest.mark.parametrize(
    ("model", "interface"), [(TrackModel, "Track"), (TrackStatsModel, "TrackStats")]
)
def test_models_match_the_web_types(
    model: type[TrackModel | TrackStatsModel], interface: str
) -> None:
    aliases = {field.alias or name for name, field in model.model_fields.items()}
    assert aliases == interface_fields(interface)


def test_models_take_python_and_json_names() -> None:
    by_name = TrackStatsModel(
        play_count=1, skip_count=2, score=None, rating=None, first_played=3, last_played=4
    )
    assert TrackStatsModel.model_validate(by_name.model_dump()) == by_name
    assert by_name.model_dump()["playCount"] == 1


def add_library(db: Database) -> tuple[int, list[int]]:
    with db.write() as conn:
        profile = make_profile(conn)
        ids = [make_track(conn), make_track(conn, missing_since=10), make_track(conn)]
    return profile, ids


def test_get_tracks(client: TestClient) -> None:
    profile, (a, b, c) = add_library(client.app.state.db)  # type: ignore[attr-defined]
    response = client.get(
        f"/api/tracks?ids={c},999,{b},{a}", headers={"X-Fig-Profile": str(profile)}
    )
    assert response.status_code == 200
    tracks = response.json()["tracks"]
    assert [t["id"] for t in tracks] == [c, b, a]
    assert [t["missing"] for t in tracks] == [False, True, False]
    assert tracks[0]["stats"] == ZERO_STATS
    assert "albumArtist" in tracks[0]


def test_get_tracks_limit(client: TestClient) -> None:
    profile, (a, *_) = add_library(client.app.state.db)  # type: ignore[attr-defined]
    headers = {"X-Fig-Profile": str(profile)}
    response = client.get("/api/tracks?ids=" + ",".join([str(a)] * 500), headers=headers)
    assert len(response.json()["tracks"]) == 500
    response = client.get("/api/tracks?ids=" + ",".join([str(a)] * 501), headers=headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "too_many_ids"
    assert client.get("/api/tracks?ids=", headers=headers).json() == {"tracks": []}


@pytest.mark.parametrize("query", ["", "?ids=a", "?ids=1,", "?ids=1.5", "?ids=" + "9" * 5000])
def test_get_tracks_bad_ids(client: TestClient, query: str) -> None:
    profile, _ = add_library(client.app.state.db)  # type: ignore[attr-defined]
    response = client.get(f"/api/tracks{query}", headers={"X-Fig-Profile": str(profile)})
    assert response.status_code == 400
    assert set(response.json()["error"]) == {"code", "message"}


@pytest.mark.parametrize("value", [None, "", "x", "1.0", "-1", "+1", "999", "9" * 30])
def test_a_profile_is_required(client: TestClient, value: str | None) -> None:
    add_library(client.app.state.db)  # type: ignore[attr-defined]
    headers = {} if value is None else {"X-Fig-Profile": value}
    response = client.get("/api/tracks?ids=1", headers=headers)
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_profile"
