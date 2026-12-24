"""What one listener has played, play by play or added up. Skips do not count.

Songs that are missing from the library are part of the history.
"""

import sqlite3
from typing import Literal

from fig.api.models import ApiModel
from fig.context_music import GROUP_ARTIST

By = Literal["play", "track", "artist", "album"]

# "+kind" keeps the choice of index with profile_id.
_PLAYED = "FROM plays WHERE profile_id = ? AND +kind = 'play' AND at >= ? AND at < ?"

# Plays are added up by track first, so that each track is joined only once.
_PER_TRACK = f"WITH heard AS (SELECT track_id, count(*) AS plays {_PLAYED} GROUP BY track_id)"
_HEARD = "FROM heard h CROSS JOIN tracks t ON t.id = h.track_id"

# The columns of an item, and after them the order, which ends in something unique so that
# pages neither repeat nor skip.
_GROUPED = {
    "track": (
        f"{_PER_TRACK} SELECT NULL AS at, h.plays, t.id AS track_id, t.title, t.artist, t.album"
        f" {_HEARD}",
        "plays DESC, fold(title), title, fold(artist), fold(album), track_id",
    ),
    "artist": (
        f"{_PER_TRACK} SELECT NULL AS at, sum(h.plays) AS plays, NULL AS track_id, '' AS title,"
        f" t.artist, '' AS album {_HEARD} WHERE t.artist <> '' GROUP BY t.artist",
        "plays DESC, fold(artist), artist",
    ),
    "album": (
        f"{_PER_TRACK} SELECT NULL AS at, sum(h.plays) AS plays, NULL AS track_id, '' AS title,"
        f" {GROUP_ARTIST} AS artist, t.album {_HEARD} WHERE t.album <> ''"
        " GROUP BY t.album, 5",
        "plays DESC, fold(album), fold(artist), album, artist",
    ),
}


class Item(ApiModel):
    at: int | None  # the time of one play, and null for a sum
    plays: int
    track_id: int | None  # null for an artist or an album
    title: str
    artist: str
    album: str


class History(ApiModel):
    total: int  # before the limit
    items: list[Item]


def read_history(
    conn: sqlite3.Connection,
    profile_id: int,
    by: By,
    *,
    since: int,
    until: int,
    limit: int,
    offset: int,
) -> History:
    """The plays from `since` up to, not including, `until`.

    By play, the newest first. Otherwise the most played first, and then by name.
    The connection must come from Database, which adds `fold`.
    """
    params = (profile_id, since, until)
    if by == "play":
        total = conn.execute(f"SELECT count(*) {_PLAYED}", params).fetchone()[0]
        # The page is found before the tracks are joined, so that only its rows are.
        rows = conn.execute(
            "SELECT p.at, 1 AS plays, t.id AS track_id, t.title, t.artist, t.album FROM"  # noqa: S608
            f" (SELECT rowid AS n, track_id, at {_PLAYED}"
            " ORDER BY at DESC, n DESC LIMIT ? OFFSET ?) p"
            " CROSS JOIN tracks t ON t.id = p.track_id ORDER BY p.at DESC, p.n DESC",
            (*params, limit, offset),
        ).fetchall()
    else:
        select, order = _GROUPED[by]
        found = conn.execute(
            f"{select} ORDER BY {order}",
            params,
        ).fetchall()
        total, rows = len(found), found[offset : offset + limit]
    return History(total=total, items=[Item.model_validate(dict(row)) for row in rows])
