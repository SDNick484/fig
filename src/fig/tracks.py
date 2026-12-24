"""Tracks as the API shows them."""

import json
import sqlite3
from collections.abc import Sequence

from fig.api.models import TrackModel, TrackStatsModel

# SQLite integers are 64 bit. A number outside that range names no track.
_LARGEST_ID = 2**63 - 1


def load_track_stats(
    conn: sqlite3.Connection, ids: Sequence[int], profile_id: int
) -> dict[int, TrackStatsModel]:
    """One profile's statistics for each of the ids, empty where there are none."""
    rows = conn.execute(
        "SELECT track_id, play_count, skip_count, score, rating, first_played, last_played"
        " FROM stats WHERE profile_id = ? AND track_id IN (SELECT value FROM json_each(?))",
        (profile_id, json.dumps(list(ids))),
    )
    found = {
        row["track_id"]: TrackStatsModel(
            play_count=row["play_count"],
            skip_count=row["skip_count"],
            score=row["score"],
            rating=row["rating"],
            first_played=row["first_played"],
            last_played=row["last_played"],
        )
        for row in rows
    }
    empty = TrackStatsModel(
        play_count=0,
        skip_count=0,
        score=None,
        rating=None,
        first_played=None,
        last_played=None,
    )
    return {i: found.get(i, empty) for i in ids}


def track_models(conn: sqlite3.Connection, ids: Sequence[int], profile_id: int) -> list[TrackModel]:
    """The tracks in the order asked, with repeats. Unknown ids are left out.

    The number of queries does not depend on the number of ids, and the ids are
    bound as one JSON array, so SQLite's limit on variables does not apply.
    """
    wanted = json.dumps([i for i in ids if 0 < i <= _LARGEST_ID])
    rows = conn.execute(
        "SELECT id, title, artist, effective_album_artist, album, year, effective_original_year,"
        " genre, composer, track_no, disc_no, length_ms, codec, bitrate, missing_since"
        " FROM tracks WHERE id IN (SELECT value FROM json_each(?))",
        (wanted,),
    ).fetchall()
    stats = load_track_stats(conn, [row["id"] for row in rows], profile_id)
    found = {
        row["id"]: TrackModel(
            id=row["id"],
            title=row["title"],
            artist=row["artist"],
            album_artist=row["effective_album_artist"],
            album=row["album"],
            year=(
                row["year"]
                if row["effective_original_year"] is None
                else row["effective_original_year"]
            ),
            genre=row["genre"],
            composer=row["composer"],
            track_no=row["track_no"],
            disc_no=row["disc_no"],
            length_ms=row["length_ms"] or 0,
            codec=row["codec"],
            bitrate=row["bitrate"],
            missing=row["missing_since"] is not None,
            stats=stats[row["id"]],
        )
        for row in rows
    }
    return [found[i] for i in ids if i in found]
