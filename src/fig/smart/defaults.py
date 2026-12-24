"""The smart playlists that every profile starts with.

The list follows Clementine, src/library/library.cpp, commit de961d081.

Copyright 2010, David Sansome <me@davidsansome.com>

SPDX-License-Identifier: GPL-3.0-or-later
"""

import sqlite3

from fig import playlists
from fig.db import Database

_EACH = 50


def _rules(sort: str | None, *, over_zero: str = "", unplayed: bool = False) -> dict[str, object]:
    """Highest first by `sort`, or random. At most one term narrows the tracks."""
    terms: list[dict[str, object]] = []
    if over_zero:
        terms.append({"field": over_zero, "op": "greater", "value": 0})
    if unplayed:
        terms.append({"field": "playCount", "op": "equals", "value": 0})
    return {
        "match": "all" if terms else "everything",
        "terms": terms,
        "sort": "random" if sort is None else {"field": sort, "descending": True},
        "limit": _EACH,
    }


DEFAULTS = (
    ("Favorite tracks", _rules("score", over_zero="score")),
    ("Most played", _rules("playCount", over_zero="playCount")),
    ("Never played", _rules(None, unplayed=True)),
    ("Last played", _rules("lastPlayed", over_zero="playCount")),
    ("Newest tracks", _rules("addedAt")),
)


def ensure_defaults(conn: sqlite3.Connection, profile_id: int) -> None:
    """Give a profile the defaults, once, so that a deleted one stays deleted.

    `conn` comes from `db.write()`.
    """
    given = conn.execute(
        "INSERT OR IGNORE INTO smart_defaults (profile_id) VALUES (?)", (profile_id,)
    )
    if given.rowcount:
        for name, rules in DEFAULTS:
            playlists.create(conn, profile_id, name, rules=rules)


def ensure_all_defaults(db: Database) -> None:
    """For the profiles that already exist when the server starts."""
    with db.write() as conn:
        for row in conn.execute("SELECT id FROM profiles ORDER BY id").fetchall():
            ensure_defaults(conn, row["id"])
