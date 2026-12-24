"""Saved playlists, one set per profile.

Every function takes the connection of a transaction that the caller holds, so a
change is whole or not at all. Those that change something need `db.write()`,
whose lock also makes the revision check in replace() safe.
"""

import json
import sqlite3
import time
from collections.abc import Mapping, Sequence
from typing import cast

from fig.errors import ApiError

# SQLite integers are 64 bit. A number outside that range names nothing.
_LARGEST_ID = 2**63 - 1


class StaleRevision(Exception):
    """The playlist changed since the caller loaded it."""

    def __init__(self, revision: int) -> None:
        super().__init__(revision)
        self.revision = revision


def list_for(conn: sqlite3.Connection, profile_id: int) -> list[sqlite3.Row]:
    """Rows of id, name, kind, revision, and track_count, in the profile's order."""
    return conn.execute(
        "SELECT p.id, p.name, p.kind, p.revision,"
        " (SELECT count(*) FROM playlist_items i WHERE i.playlist_id = p.id) AS track_count"
        " FROM playlists p WHERE p.profile_id = ? ORDER BY p.position, p.id",
        (profile_id,),
    ).fetchall()


def find(conn: sqlite3.Connection, profile_id: int, playlist_id: int) -> sqlite3.Row:
    """The playlist's row. Another profile's playlist is as absent as no playlist."""
    if 0 < playlist_id <= _LARGEST_ID:
        row: sqlite3.Row | None = conn.execute(
            "SELECT * FROM playlists WHERE id = ? AND profile_id = ?", (playlist_id, profile_id)
        ).fetchone()
        if row is not None:
            return row
    raise ApiError(404, "not_found", "No such playlist")


def track_ids(conn: sqlite3.Connection, playlist_id: int) -> list[int]:
    """In order, with repeats and missing tracks. Empty for a smart playlist."""
    rows = conn.execute(
        "SELECT track_id FROM playlist_items WHERE playlist_id = ? ORDER BY position",
        (playlist_id,),
    )
    return [row["track_id"] for row in rows]


def _check_tracks(conn: sqlite3.Connection, ids: Sequence[int]) -> str:
    """Refuse an unknown track, and return the ids as one JSON array to bind."""
    if all(0 < i <= _LARGEST_ID for i in ids):
        wanted = json.dumps(list(ids))
        unknown = conn.execute(
            "SELECT 1 FROM json_each(?) AS wanted"
            " WHERE NOT EXISTS (SELECT 1 FROM tracks WHERE tracks.id = wanted.value) LIMIT 1",
            (wanted,),
        ).fetchone()
        if unknown is None:
            return wanted
    raise ApiError(400, "unknown_track", "trackIds names a track that does not exist")


def _add_items(conn: sqlite3.Connection, playlist_id: int, wanted: str) -> None:
    # In a JSON array, json_each's key is the index.
    conn.execute(
        "INSERT INTO playlist_items (playlist_id, position, track_id)"
        " SELECT ?, key, value FROM json_each(?)",
        (playlist_id, wanted),
    )


def create(
    conn: sqlite3.Connection,
    profile_id: int,
    name: str,
    *,
    track_ids: Sequence[int] = (),
    rules: Mapping[str, object] | None = None,
) -> int:
    """Add a playlist after the profile's others and return its id.

    With rules it is a smart playlist, which holds no tracks of its own.
    """
    if rules is not None and track_ids:
        raise ValueError("a smart playlist holds no tracks")
    wanted = _check_tracks(conn, track_ids)
    now = int(time.time())
    cursor = conn.execute(
        "INSERT INTO playlists (profile_id, name, position, kind, rules, created_at, updated_at)"
        " SELECT ?, ?, count(*), ?, ?, ?, ? FROM playlists WHERE profile_id = ?",
        (
            profile_id,
            name,
            "static" if rules is None else "smart",
            None if rules is None else json.dumps(rules),
            now,
            now,
            profile_id,
        ),
    )
    playlist_id = cast(int, cursor.lastrowid)  # set by the insert above
    _add_items(conn, playlist_id, wanted)
    return playlist_id


def replace(
    conn: sqlite3.Connection,
    profile_id: int,
    playlist_id: int,
    ids: Sequence[int],
    *,
    base_revision: int,
    force: bool = False,
) -> int:
    """Replace the tracks of a static playlist and return its new revision."""
    row = find(conn, profile_id, playlist_id)
    if row["kind"] != "static":
        raise ApiError(400, "smart_playlist", "A smart playlist's tracks come from its rules")
    wanted = _check_tracks(conn, ids)
    revision: int = row["revision"]
    if base_revision != revision and not force:
        raise StaleRevision(revision)
    conn.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))
    _add_items(conn, playlist_id, wanted)
    conn.execute(
        "UPDATE playlists SET revision = ?, updated_at = ? WHERE id = ?",
        (revision + 1, int(time.time()), playlist_id),
    )
    return revision + 1


def set_rules(
    conn: sqlite3.Connection,
    profile_id: int,
    playlist_id: int,
    rules: Mapping[str, object],
    *,
    base_revision: int,
) -> int:
    """Replace the rules of a smart playlist and return its new revision."""
    row = find(conn, profile_id, playlist_id)
    if row["kind"] != "smart":
        raise ValueError("a static playlist has no rules")
    revision: int = row["revision"]
    if base_revision != revision:
        raise StaleRevision(revision)
    conn.execute(
        "UPDATE playlists SET rules = ?, revision = ?, updated_at = ? WHERE id = ?",
        (json.dumps(rules), revision + 1, int(time.time()), playlist_id),
    )
    return revision + 1


def rename(conn: sqlite3.Connection, profile_id: int, playlist_id: int, name: str) -> None:
    find(conn, profile_id, playlist_id)
    conn.execute(
        "UPDATE playlists SET name = ?, updated_at = ? WHERE id = ?",
        (name, int(time.time()), playlist_id),
    )


def _number(conn: sqlite3.Connection, ids: Sequence[int]) -> None:
    conn.executemany(
        "UPDATE playlists SET position = ? WHERE id = ?",
        [(position, playlist_id) for position, playlist_id in enumerate(ids)],
    )


def move(conn: sqlite3.Connection, profile_id: int, playlist_id: int, position: int) -> None:
    """Put one playlist at a position from 0, or last if that is past the end."""
    find(conn, profile_id, playlist_id)
    order = [row["id"] for row in list_for(conn, profile_id)]
    order.remove(playlist_id)
    order.insert(min(position, len(order)), playlist_id)
    _number(conn, order)


def delete(conn: sqlite3.Connection, profile_id: int, playlist_id: int) -> None:
    find(conn, profile_id, playlist_id)
    conn.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))
    _number(conn, [row["id"] for row in list_for(conn, profile_id)])
