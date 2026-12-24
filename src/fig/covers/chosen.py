"""Covers that somebody chose for an album.

A choice is recorded for each song of the album, so it outlives a rescan, a moved
folder, and edited tags. The latest choice that any song of an album carries is the
cover of the whole album (fig.covers.local.cover_for reads it that way), and after each
scan it is written to the songs that lack it.

The image is kept as it was sent, because it cannot be rebuilt. An original is put in
place, and deleted, only inside a write transaction. So neither process can delete one
that the other is about to record, and a crash leaves at most a file too many, which
the next clean-up removes.
"""

import json
import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager

from fig.context_music import _GROUP_ARTIST, _albums
from fig.covers.local import cover_for
from fig.covers.store import CoverStore

log = logging.getLogger(__name__)


class UnknownTrack(LookupError):
    """There is no track with this id."""


@contextmanager
def _writing(conn: sqlite3.Connection) -> Iterator[None]:
    """One transaction, holding the write lock from the start."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _album(conn: sqlite3.Connection, track_id: int) -> tuple[str, str]:
    row = conn.execute(
        f"SELECT album, {_GROUP_ARTIST} AS group_artist FROM tracks WHERE id = ?",  # noqa: S608
        (track_id,),
    ).fetchone()
    if row is None:
        raise UnknownTrack(track_id)
    return row["album"], row["group_artist"]


def _songs(conn: sqlite3.Connection, track_id: int) -> list[int]:
    """The ids of the songs in the track's album, with those whose files are missing.

    A song without an album name is alone. A missing song keeps the compilation flag it
    had, so it can be filed under another artist until it returns. Such a song, from the
    same folder, is counted in, or it would bring an older choice back with it.
    """
    album, artist = _album(conn, track_id)
    if not album:
        return [track_id]
    rows = conn.execute(
        "WITH songs AS MATERIALIZED (SELECT id, directory, album_artist FROM tracks"  # noqa: S608
        f"  WHERE album = ?1 AND {_GROUP_ARTIST} = ?2)"
        " SELECT id FROM songs UNION SELECT id FROM tracks"
        " WHERE album = ?1 AND album_artist = '' AND +missing_since IS NOT NULL"
        " AND directory IN (SELECT directory FROM songs WHERE album_artist = '')",
        (album, artist),
    )
    return [row["id"] for row in rows]


def _delete_unused(conn: sqlite3.Connection, store: CoverStore) -> None:
    """Delete the originals that no song refers to."""
    try:
        with _writing(conn):  # for the lock: nothing is written
            used = {row["hash"] for row in conn.execute("SELECT hash FROM chosen_covers")}
            store.delete_originals_except(used)
    except (OSError, sqlite3.Error):  # what was asked for is done, and the next one cleans up
        log.warning("unused chosen covers could not be deleted", exc_info=True)


def choose_cover(conn: sqlite3.Connection, store: CoverStore, track_id: int, data: bytes) -> str:
    """Make the image the cover of the track's album, and return its hash.

    Raises BadImage or UnknownTrack, and then nothing has changed. `conn` must be in
    autocommit mode, as from Database.connect().
    """
    _album(conn, track_id)  # before the work of decoding
    hash = store.put(data)
    waiting = store.write_original(data)
    try:
        with _writing(conn):
            songs = _songs(conn, track_id)
            store.keep_original(waiting, hash)
            conn.execute(
                "INSERT INTO chosen_covers (track_id, hash, choice)"
                " SELECT value, ?, (SELECT coalesce(max(choice), 0) + 1 FROM chosen_covers)"
                " FROM json_each(?) WHERE true"
                " ON CONFLICT (track_id) DO UPDATE"
                " SET hash = excluded.hash, choice = excluded.choice",
                (hash, json.dumps(songs)),
            )
    finally:
        waiting.unlink(missing_ok=True)
    _delete_unused(conn, store)
    return hash


def forget_cover(conn: sqlite3.Connection, store: CoverStore, track_id: int) -> str | None:
    """Forget every choice for the track's album, and return the cover it has without one.

    That is the cover of the album's first song, which stands for the album in lists. No
    provider is asked. Raises UnknownTrack. `conn` must be in autocommit mode.
    """
    with _writing(conn):
        key = _album(conn, track_id)
        conn.execute(
            "DELETE FROM chosen_covers WHERE track_id IN (SELECT value FROM json_each(?))",
            (json.dumps(_songs(conn, track_id)),),
        )
    _delete_unused(conn, store)
    albums = _albums(conn, [key]) if key[0] else []
    return cover_for(conn, store, albums[0].cover_track_id if albums else track_id)


def settle_choices(conn: sqlite3.Connection, store: CoverStore) -> None:
    """Record each album's latest choice for all of its songs, and delete unused originals.

    For the songs that a scan added to an album, or moved to it.
    """
    with _writing(conn):
        conn.execute(
            f"""
            WITH songs AS MATERIALIZED (
                SELECT id, album, {_GROUP_ARTIST} AS group_artist FROM tracks
                WHERE album != '' AND album IN (
                    SELECT t.album FROM chosen_covers c JOIN tracks t ON t.id = c.track_id)
            ), latest AS MATERIALIZED (
                -- SQLite takes `hash` from the row that has the maximum.
                SELECT album, group_artist, hash, max(choice) AS choice
                FROM songs JOIN chosen_covers ON track_id = id
                GROUP BY album, group_artist
            )
            INSERT INTO chosen_covers (track_id, hash, choice)
            SELECT id, hash, choice FROM songs JOIN latest USING (album, group_artist) WHERE true
            ON CONFLICT (track_id) DO UPDATE SET hash = excluded.hash, choice = excluded.choice
                WHERE excluded.choice > chosen_covers.choice
            """  # noqa: S608
        )
    _delete_unused(conn, store)
