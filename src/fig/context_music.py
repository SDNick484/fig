"""What the Music context tab shows.

Missing tracks are left out of every list. An album is an album name and an album
artist, and a compilation with no album artist tag is by Various Artists.
"""

import json
import sqlite3
from collections.abc import Sequence

from fig.api.models import AlbumRefModel

VARIOUS_ARTISTS = "Various Artists"
FAVORITE_TRACKS = 10
RECENT_TRACKS = 10
HOME_ALBUMS = 8
# A favorite album has at least this many tracks that were played.
PLAYED_FOR_A_FAVORITE = 3

# The album artist that an album is grouped by. The columns are those of `tracks`.
_GROUP_ARTIST = (
    "CASE WHEN compilation_effective AND album_artist = ''"
    f" THEN '{VARIOUS_ARTISTS}' ELSE effective_album_artist END"
)
GROUP_ARTIST = _GROUP_ARTIST  # listening history groups albums the same way

# "+missing_since" keeps SQLite from choosing that column's index, which would
# read nearly the whole library.

AlbumKey = tuple[str, str]  # album, album artist


def _albums(conn: sqlite3.Connection, keys: Sequence[AlbumKey]) -> list[AlbumRefModel]:
    """The albums in the order of the keys, each counted over all of its tracks."""
    names = json.dumps([album for album, _ in keys])
    rows = conn.execute(
        f"SELECT id, album, {_GROUP_ARTIST} AS group_artist,"  # noqa: S608
        " coalesce(effective_original_year, year) AS released"
        " FROM tracks WHERE album IN (SELECT value FROM json_each(?)) AND +missing_since IS NULL"
        " ORDER BY coalesce(disc_no, 1), track_no IS NULL, track_no, path",
        (names,),
    )
    wanted = set(keys)
    found: dict[AlbumKey, AlbumRefModel] = {}
    for row in rows:
        key = (row["album"], row["group_artist"])
        if key not in wanted:
            continue  # another artist's album of the same name
        album = found.get(key)
        if album is None:
            found[key] = AlbumRefModel(
                album=key[0],
                album_artist=key[1],
                year=row["released"],
                track_count=1,
                cover_track_id=row["id"],
            )
            continue
        album.track_count += 1
        if row["released"] is not None:
            album.year = max(row["released"], album.year or row["released"])
    return [found[key] for key in keys if key in found]


def favorite_tracks(
    conn: sqlite3.Connection, profile_id: int, artist: str, compilation: bool
) -> list[int]:
    """The ids of the profile's favorite tracks by the artist.

    For a compilation, `artist` is the track's artist, and else the album artist.
    """
    if not artist:
        return []
    column = "artist" if compilation else "effective_album_artist"
    rows = conn.execute(
        "SELECT t.id FROM tracks t CROSS JOIN stats s"  # noqa: S608
        " ON s.profile_id = ? AND s.track_id = t.id"
        f" WHERE t.{column} = ? AND +t.missing_since IS NULL"
        " AND (s.play_count > 0 OR s.rating IS NOT NULL)"
        " ORDER BY s.score DESC NULLS LAST, s.rating DESC NULLS LAST, s.play_count DESC, t.id"
        " LIMIT ?",
        (profile_id, artist, FAVORITE_TRACKS),
    )
    return [row["id"] for row in rows]


def other_albums(
    conn: sqlite3.Connection, artist: str, compilation: bool, current_album: str
) -> list[AlbumRefModel]:
    """The artist's albums other than the current one, newest first.

    For a compilation these are the albums that hold tracks by the track's artist,
    and else the albums by the album artist.
    """
    if not artist:
        return []
    column = "artist" if compilation else "effective_album_artist"
    rows = conn.execute(
        f"SELECT DISTINCT album, {_GROUP_ARTIST} AS group_artist FROM tracks"  # noqa: S608
        f" WHERE {column} = ? AND album <> '' AND +missing_since IS NULL",
        (artist,),
    )
    keys = [(row["album"], row["group_artist"]) for row in rows]
    current = (current_album, VARIOUS_ARTISTS if compilation else artist)
    if not compilation:
        # A compilation that the artist is on is not an album by them.
        keys = [key for key in keys if key[1] == artist]
    albums = _albums(conn, [key for key in keys if key != current])
    albums.sort(key=lambda a: (a.year is None, -(a.year or 0), a.album.casefold(), a.album_artist))
    return albums


def recent_tracks(conn: sqlite3.Connection, profile_id: int) -> list[int]:
    """The ids of the tracks the profile played last, the latest first."""
    rows = conn.execute(
        "SELECT s.track_id FROM stats s CROSS JOIN tracks t ON t.id = s.track_id"
        " WHERE s.profile_id = ? AND s.last_played IS NOT NULL AND +t.missing_since IS NULL"
        " ORDER BY s.last_played DESC, s.track_id DESC LIMIT ?",
        (profile_id, RECENT_TRACKS),
    )
    return [row["track_id"] for row in rows]


def newest_albums(conn: sqlite3.Connection) -> list[AlbumRefModel]:
    """The albums that a track was last added to."""
    rows = conn.execute(
        f"SELECT album, {_GROUP_ARTIST} AS group_artist FROM tracks"  # noqa: S608
        " WHERE album <> '' AND +missing_since IS NULL"
        " GROUP BY album, group_artist ORDER BY max(added_at) DESC, max(id) DESC LIMIT ?",
        (HOME_ALBUMS,),
    )
    return _albums(conn, [(row["album"], row["group_artist"]) for row in rows])


def favorite_albums(conn: sqlite3.Connection, profile_id: int) -> list[AlbumRefModel]:
    """The albums with the best average score over their played tracks."""
    rows = conn.execute(
        f"SELECT album, {_GROUP_ARTIST} AS group_artist"  # noqa: S608
        " FROM stats s CROSS JOIN tracks t ON t.id = s.track_id"
        " WHERE s.profile_id = ? AND s.play_count > 0 AND album <> ''"
        " AND +missing_since IS NULL"
        " GROUP BY album, group_artist HAVING count(*) >= ?"
        " ORDER BY avg(s.score) DESC, album, group_artist LIMIT ?",
        (profile_id, PLAYED_FOR_A_FAVORITE, HOME_ALBUMS),
    )
    return _albums(conn, [(row["album"], row["group_artist"]) for row in rows])
