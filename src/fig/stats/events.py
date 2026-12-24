"""Record what a profile heard and how it rated it. Call these inside `db.write()`."""

import json
import sqlite3
from collections.abc import Sequence

from fig.api.models import PlayEventModel
from fig.stats.score import new_score

# SQLite integers are 64 bit. A number outside that range names no track.
_LARGEST_ID = 2**63 - 1


def apply_events(
    conn: sqlite3.Connection, profile_id: int, events: Sequence[PlayEventModel], now: int
) -> list[str]:
    """Apply the events in the order given, and return the ids that are dealt with.

    That is every id: one seen before changes nothing, and one for an unknown
    track is dropped, so that a client never sends either again.
    """
    wanted = json.dumps([e.track_id for e in events if 0 < e.track_id <= _LARGEST_ID])
    known = {
        row["id"]
        for row in conn.execute(
            "SELECT id FROM tracks WHERE id IN (SELECT value FROM json_each(?))", (wanted,)
        )
    }
    for event in events:
        if event.track_id in known:
            _apply(conn, profile_id, event, now)
    return list(dict.fromkeys(e.id for e in events))


def _apply(conn: sqlite3.Connection, profile_id: int, event: PlayEventModel, now: int) -> None:
    played = event.kind == "play"
    fraction = 1.0 if played else min(max(event.fraction, 0.0), 1.0)
    at = int(min(max(event.at, 0), now))
    started = None if event.started_at is None else int(min(max(event.started_at, 0), at))
    added = conn.execute(
        "INSERT INTO plays (profile_id, event_id, track_id, kind, fraction, at, started_at)"
        " VALUES (?, ?, ?, ?, ?, ?, ?) ON CONFLICT DO NOTHING",
        (profile_id, event.id, event.track_id, event.kind, fraction, at, started),
    ).rowcount
    if not added:
        return
    before = conn.execute(
        "SELECT play_count, skip_count, score FROM stats WHERE profile_id = ? AND track_id = ?",
        (profile_id, event.track_id),
    ).fetchone()
    plays, skips, score = tuple(before) if before else (0, 0, None)
    # As in Clementine, a skip does not count as having played the track, so it
    # leaves the two times alone. min() and max() give NULL if either side is.
    heard = at if played else None
    conn.execute(
        "INSERT INTO stats (profile_id, track_id, play_count, skip_count, score,"
        " first_played, last_played) VALUES (?, ?, ?, ?, ?, ?, ?)"
        " ON CONFLICT (profile_id, track_id) DO UPDATE SET"
        " play_count = play_count + excluded.play_count,"
        " skip_count = skip_count + excluded.skip_count,"
        " score = excluded.score,"
        " first_played = min(coalesce(first_played, excluded.first_played),"
        " coalesce(excluded.first_played, first_played)),"
        " last_played = max(coalesce(last_played, excluded.last_played),"
        " coalesce(excluded.last_played, last_played))",
        (
            profile_id,
            event.track_id,
            int(played),
            int(not played),
            new_score(score or 0.0, plays, skips, fraction),
            heard,
            heard,
        ),
    )


def set_rating(
    conn: sqlite3.Connection, profile_id: int, track_id: int, rating: int | None
) -> None:
    """Rate a track that exists. Nothing else about it changes."""
    conn.execute(
        "INSERT INTO stats (profile_id, track_id, rating) VALUES (?, ?, ?)"
        " ON CONFLICT (profile_id, track_id) DO UPDATE SET rating = excluded.rating",
        (profile_id, track_id, rating),
    )
