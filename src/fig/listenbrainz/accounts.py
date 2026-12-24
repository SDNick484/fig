"""A profile's ListenBrainz account, and which plays are still to be sent to it.

There is no queue of plays. What to send follows from the plays, the time the account was
connected, and the record of what each account has. So nothing can be lost in between.

A change that follows from an answer names the token that was used. If the listener has
replaced it or disconnected in the meantime, the answer says nothing about the account as it
is now, and the change is not made.
"""

import json
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass, field

from fig.listenbrainz.client import EARLIEST, Play

# How long to wait after the first failure, the second, and so on. The last one repeats.
RETRY_DELAYS = (60.0, 300.0, 1800.0, 7200.0, 86400.0)


@dataclass(frozen=True, slots=True)
class Account:
    profile_id: int
    user_name: str
    token: str = field(repr=False)
    since: int
    refused: bool
    failures: int
    retry_at: float

    def wait(self, now: float) -> float:
        """Seconds until the next try. A time too far ahead is from a clock that was wrong."""
        left = self.retry_at - now
        return left if 0 < left <= RETRY_DELAYS[-1] else 0.0


@dataclass(frozen=True, slots=True)
class Counts:
    waiting: int
    past: int  # not sent, and not asked for
    last_sent_at: int | None


# The listening time that a play needs, as in web/src/listening/tracker.ts. A song shorter
# than the least time counts when it ends. Plays from before fig recorded the start need it.
_NEEDED_MS = (
    "CASE WHEN coalesce(t.length_ms, 0) <= 0 THEN 240000"
    " WHEN t.length_ms < 31000 THEN t.length_ms"
    " ELSE min(240000, max(31000, t.length_ms / 2)) END"
)
_START = f"coalesce(p.started_at, p.at - ({_NEEDED_MS}) / 1000)"
# Plays that the account does not have and that can be sent.
_UNSENT = f"""
    FROM plays p JOIN tracks t ON t.id = p.track_id
    WHERE p.profile_id = :profile AND p.kind = 'play'
    AND trim(t.title) <> '' AND trim(t.artist) <> ''
    AND {_START} >= {EARLIEST}
    AND NOT EXISTS (SELECT 1 FROM listenbrainz_sent s WHERE s.profile_id = p.profile_id
        AND s.user_name = :user AND s.event_id = p.event_id)
"""  # noqa: S608


def load(conn: sqlite3.Connection, profile_id: int) -> Account | None:
    row = conn.execute(
        "SELECT * FROM listenbrainz_accounts WHERE profile_id = ?", (profile_id,)
    ).fetchone()
    return None if row is None else Account(**{**dict(row), "refused": bool(row["refused"])})


def connected_profiles(conn: sqlite3.Connection) -> list[int]:
    rows = conn.execute("SELECT profile_id FROM listenbrainz_accounts ORDER BY profile_id")
    return [row["profile_id"] for row in rows]


def connect(
    conn: sqlite3.Connection, profile_id: int, token: str, user_name: str, now: float
) -> None:
    """Store a token that was checked.

    A new token for the account that is connected goes on where the old one stopped. For
    any other, only plays from now on are sent. Plays have whole seconds, so those of the
    present second may be from before, and do not count as after.
    """
    conn.execute(
        "INSERT INTO listenbrainz_accounts (profile_id, user_name, token, since)"
        " SELECT id, ?, ?, ? FROM profiles WHERE id = ?"  # it may just have been deleted
        " ON CONFLICT (profile_id) DO UPDATE SET"
        " since = CASE WHEN user_name = excluded.user_name THEN since ELSE excluded.since END,"
        " user_name = excluded.user_name, token = excluded.token,"
        " refused = 0, failures = 0, retry_at = 0",
        (user_name, token, int(now) + 1, profile_id),
    )


def ask_for_past(conn: sqlite3.Connection, profile_id: int) -> None:
    conn.execute("UPDATE listenbrainz_accounts SET since = 0 WHERE profile_id = ?", (profile_id,))


def disconnect(conn: sqlite3.Connection, profile_id: int) -> None:
    """Forget the token. What the account has stays on record."""
    conn.execute("DELETE FROM listenbrainz_accounts WHERE profile_id = ?", (profile_id,))


def count(conn: sqlite3.Connection, account: Account) -> Counts:
    names = {"profile": account.profile_id, "user": account.user_name, "since": account.since}
    waiting, past = conn.execute(
        "SELECT count(*) FILTER (WHERE p.at >= :since), count(*) FILTER (WHERE p.at < :since)"
        + _UNSENT,
        names,
    ).fetchone()
    (last,) = conn.execute(
        "SELECT max(sent_at) FROM listenbrainz_sent WHERE profile_id = :profile"
        " AND user_name = :user",
        names,
    ).fetchone()
    return Counts(waiting, past, last)


def next_plays(conn: sqlite3.Connection, account: Account, limit: int) -> list[Play]:
    """The oldest plays to send."""
    rows = conn.execute(
        f"SELECT p.event_id, {_START} AS started_at, t.title, t.artist, t.album, t.length_ms,"
        " t.mb_artist_id, t.mb_release_id, t.mb_release_group_id, t.mb_recording_id"
        f"{_UNSENT} AND p.at >= :since ORDER BY 2, 1 LIMIT :limit",
        {
            "profile": account.profile_id,
            "user": account.user_name,
            "since": account.since,
            "limit": limit,
        },
    )
    return [Play(**dict(row)) for row in rows]


def record(
    conn: sqlite3.Connection, account: Account, event_ids: Iterable[str], sent_at: int | None
) -> None:
    """These plays are done with for the account that the token belongs to.

    Always under the name they were sent to, whatever is connected now. `sent_at` is None for
    plays that ListenBrainz does not take.
    """
    conn.execute(
        "INSERT OR IGNORE INTO listenbrainz_sent (profile_id, user_name, event_id, sent_at)"
        " SELECT p.profile_id, ?, p.event_id, ? FROM json_each(?) sent"
        " JOIN plays p ON p.profile_id = ? AND p.event_id = sent.value",
        (account.user_name, sent_at, json.dumps(list(event_ids)), account.profile_id),
    )


def answered(conn: sqlite3.Connection, account: Account) -> None:
    """ListenBrainz works again."""
    conn.execute(
        "UPDATE listenbrainz_accounts SET failures = 0, retry_at = 0"
        " WHERE profile_id = ? AND token = ?",
        (account.profile_id, account.token),
    )


def failed(conn: sqlite3.Connection, account: Account, now: float) -> None:
    delay = RETRY_DELAYS[min(account.failures, len(RETRY_DELAYS) - 1)]
    conn.execute(
        "UPDATE listenbrainz_accounts SET failures = failures + 1, retry_at = ?"
        " WHERE profile_id = ? AND token = ?",
        (now + delay, account.profile_id, account.token),
    )


def pause(conn: sqlite3.Connection, account: Account, until: float) -> None:
    conn.execute(
        "UPDATE listenbrainz_accounts SET retry_at = ? WHERE profile_id = ? AND token = ?",
        (until, account.profile_id, account.token),
    )


def refuse(conn: sqlite3.Connection, account: Account) -> None:
    conn.execute(
        "UPDATE listenbrainz_accounts SET refused = 1 WHERE profile_id = ? AND token = ?",
        (account.profile_id, account.token),
    )
