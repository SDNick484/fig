"""The cover of every album: the list for the Covers screen, and the job that keeps it true.

An album is shown by the cover of its first song, as in the rest of fig. The list only
reads the database. The job runs after each scan and looks at that song in each album.
"""

import json
import sqlite3
import time
from contextlib import closing
from typing import Literal

from fig.api.models import AlbumRefModel, ApiModel
from fig.context_music import _GROUP_ARTIST, AlbumKey, _albums
from fig.covers.chosen import settle_choices
from fig.covers.local import LOCAL_SOURCES, cover_for, track_basis
from fig.covers.store import CoverStore
from fig.jobs.worker import JobContext, RetryLater
from fig.moodbar.job import AWAY_SECONDS, _available
from fig.text import fold

KIND = "cover_check"
# Longer work goes on in a new job, so that others get their turn.
PART_SECONDS = 120.0


class CoverAlbum(ApiModel):
    track_id: int
    album: str
    album_artist: str
    year: int | None
    track_count: int
    hash: str | None
    source: Literal["chosen", "embedded", "folder", "fetched"] | None


def _present_albums(conn: sqlite3.Connection) -> list[AlbumRefModel]:
    """All albums, by album artist and name. Songs without an album name are in none."""
    rows = conn.execute(
        f"SELECT DISTINCT album, {_GROUP_ARTIST} AS group_artist FROM tracks"  # noqa: S608
        " WHERE album <> '' AND +missing_since IS NULL"
    )
    keys: list[AlbumKey] = [(row["album"], row["group_artist"]) for row in rows]
    keys.sort(key=lambda key: (fold(key[1]), fold(key[0]), key))
    return _albums(conn, keys)


def _choices(conn: sqlite3.Connection) -> dict[AlbumKey, str]:
    """The chosen cover of each album that has one."""
    rows = conn.execute(
        f"SELECT album, {_GROUP_ARTIST} AS group_artist, hash"  # noqa: S608
        " FROM chosen_covers JOIN tracks ON id = track_id ORDER BY choice"
    )
    return {(row["album"], row["group_artist"]): row["hash"] for row in rows}  # the last one wins


def _source(source: str) -> Literal["embedded", "folder", "fetched"]:
    if source == "embedded":
        return "embedded"
    return "folder" if source in LOCAL_SOURCES else "fetched"


def cover_albums(
    conn: sqlite3.Connection, missing: bool = False, text: str = ""
) -> tuple[bool, list[CoverAlbum]]:
    """Whether albums are still being looked at, and the albums.

    `missing` leaves out those with a cover, and, while the job has work, those that
    nobody has looked at yet. Each word of `text` must be in the album's name or artist.
    """
    albums = _present_albums(conn)
    chosen = _choices(conn)
    rows = conn.execute(
        "SELECT id, content_key, size, mtime_ns, has_embedded_cover,"
        " covers.track_id IS NOT NULL AS seen, hash, source, track_basis"
        " FROM tracks LEFT JOIN covers ON track_id = id"
        " WHERE id IN (SELECT value FROM json_each(?))",
        (json.dumps([album.cover_track_id for album in albums]),),
    )
    found = {row["id"]: row for row in rows}
    working = conn.execute(
        "SELECT 1 FROM jobs WHERE kind = ? AND state != 'failed'", (KIND,)
    ).fetchone()
    checking = working is not None and any(
        found[album.cover_track_id]["track_basis"] != track_basis(found[album.cover_track_id])
        for album in albums
        if (album.album, album.album_artist) not in chosen
    )

    words = (fold(text) or "").split()
    result = []
    for album in albums:
        row = found[album.cover_track_id]
        hash = chosen.get((album.album, album.album_artist))
        source: Literal["chosen", "embedded", "folder", "fetched"] | None = "chosen"
        if hash is None:
            hash = row["hash"]
            source = None if hash is None else _source(row["source"])
        if missing and (hash is not None or (checking and not row["seen"])):
            continue
        names = f"{fold(album.album_artist)}\n{fold(album.album)}"
        if not all(word in names for word in words):
            continue
        result.append(
            CoverAlbum(
                track_id=album.cover_track_id,
                album=album.album,
                album_artist=album.album_artist,
                year=album.year,
                track_count=album.track_count,
                hash=hash,
                source=source,
            )
        )
    return checking, result


def run_check(ctx: JobContext, key: str) -> None:
    """Look for the local cover of each album's first song. No provider is asked.

    An album that has not changed costs a stat and at most a listing of its folder, which
    is how a new folder image is noticed. The key is "", or the id of the last song that
    an earlier part looked at.
    """
    store = CoverStore(ctx.settings.data_dir / "covers", ctx.settings.music_dir)
    after = int(key) if key else 0
    with closing(ctx.db.connect()) as conn:
        if not key:
            settle_choices(conn, store)
        firsts = sorted(album.cover_track_id for album in _present_albums(conn))
        waiting = [track_id for track_id in firsts if track_id > after]
        end = time.monotonic() + PART_SECONDS
        done = 0
        for track_id in waiting:
            # One at least, so that every part gets further.
            if done and time.monotonic() > end:
                break
            ctx.yield_to_foreground()
            cover_for(conn, store, track_id)
            done += 1
    # Of a library that is away nothing was learned, so this part is done again.
    if waiting and not _available(ctx.settings.music_dir):
        raise RetryLater(AWAY_SECONDS)
    if done < len(waiting):
        ctx.jobs.add(KIND, str(waiting[done - 1]))
