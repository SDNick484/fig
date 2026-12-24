"""The lookup of a cover for every album that lacks one, which somebody has to start.

It sends the name of each of those albums to MusicBrainz, so nothing else may start it.
The list of albums is made at the start, and `total` counts it. An album that has gone or
has got a cover by the time its turn comes is done without asking anyone, and one that
is new meanwhile is left for the next lookup. So the numbers only ever go up to the total.

The job works for a few minutes and then goes to the back of the queue. There is one such
job at most, with the key "". All that it needs to go on is in the database, so it goes
on after a restart. Each lookup has an id of its own, by which the job notices that it was
stopped, also while it waits for its turn at a provider.
"""

import logging
import sqlite3
import time
from dataclasses import dataclass

from fig.covers.albums import cover_albums
from fig.covers.fetch_job import (
    album_key,
    all_found_nothing_lately,
    fetch_cover,
    found_nothing_lately,
)
from fig.db import Database
from fig.jobs.queue import JobQueue
from fig.jobs.worker import JobContext, RetryLater
from fig.moodbar.job import AWAY_SECONDS, _available
from fig.providers.base import TryLater
from fig.providers.service import ProviderService

log = logging.getLogger(__name__)

KIND = "cover_lookup"
KEY = ""
PART_SECONDS = 120.0
# An album that never gets an answer, or that kills the worker, is given up after this many.
MOST_TRIES = 3
# Before going on after one, two, or more failures in a row. The provider may ask for more.
WAITS = (60.0, 600.0, 3600.0)


@dataclass(frozen=True, slots=True)
class LookupStatus:
    running: bool
    done: int
    total: int
    found: int


class _Stopped(BaseException):
    """Somebody stopped this lookup. Not an Exception, so that no provider's failure hides it."""


# For the web server.


def lookup_status(db: Database) -> LookupStatus:
    """The lookup that is running, or else the last one."""
    with db.read() as conn:
        row = conn.execute(
            "SELECT done, total, found, running AND EXISTS (SELECT 1 FROM jobs"
            "  WHERE kind = ? AND key = ? AND state != 'failed') AS running"
            " FROM cover_lookup ORDER BY id DESC LIMIT 1",
            (KIND, KEY),
        ).fetchone()
    if row is None:
        return LookupStatus(False, 0, 0, 0)
    return LookupStatus(bool(row["running"]), row["done"], row["total"], row["found"])


def start_lookup(db: Database, jobs: JobQueue) -> None:
    """Start one, unless one is running. Call it only with providers turned on."""
    if lookup_status(db).running:
        return
    with db.read() as conn:
        _, albums = cover_albums(conn)
    keys = [
        album_key(album.album, album.album_artist)
        for album in albums
        # Also those that nobody has looked at yet. The job looks for a local cover first.
        if album.hash is None and album.album.strip() and album.album_artist.strip()
    ]
    searched = all_found_nothing_lately(db)
    keys = [key for key in keys if key not in searched]
    with db.write() as conn:
        conn.execute("DELETE FROM cover_lookup")
        rows = conn.execute(
            "INSERT INTO cover_lookup (running, total) VALUES (?, ?) RETURNING id",
            (bool(keys), len(keys)),
        ).fetchall()
        conn.executemany(
            "INSERT INTO cover_lookup_albums (lookup_id, key) VALUES (?, ?)",
            [(rows[0]["id"], key) for key in keys],
        )
    if keys:
        jobs.hurry(KIND, KEY)  # one that was stopped may be waiting for a provider
        jobs.add(KIND, KEY)


def stop_lookup(db: Database) -> None:
    """Stop it. The album that it is at may still be finished, and is then counted."""
    with db.write() as conn:
        conn.execute("UPDATE cover_lookup SET running = 0")


# For the worker.


def _running(conn: sqlite3.Connection) -> int | None:
    row = conn.execute("SELECT id FROM cover_lookup WHERE running").fetchone()
    return None if row is None else row["id"]


def _take(db: Database, lookup: int) -> tuple[str, int] | None:
    """The next album, and how often it was tried before, or None when there is none.

    The try is counted before it begins, in case it does not come to an end. Those that
    failed come after the others.
    """
    with db.write() as conn:
        rows = conn.execute(
            "UPDATE cover_lookup_albums SET tries = tries + 1 WHERE id ="
            " (SELECT id FROM cover_lookup_albums WHERE lookup_id = ? ORDER BY tries, id LIMIT 1)"
            " RETURNING key, tries",
            (lookup,),
        ).fetchall()
    return (rows[0]["key"], rows[0]["tries"] - 1) if rows else None


def _done(db: Database, lookup: int, key: str, found: bool | None) -> None:
    """Take it off the list, whose end is the end of the lookup.

    `found` is None for one that is given up.
    """
    with db.write() as conn:
        conn.execute(
            "DELETE FROM cover_lookup_albums WHERE lookup_id = ? AND key = ?", (lookup, key)
        )
        # Of an older lookup there is no row any more.
        conn.execute(
            "UPDATE cover_lookup SET done = done + 1, found = found + ?,"
            " failures = CASE WHEN ? THEN failures ELSE 0 END,"
            " running = running AND EXISTS (SELECT 1 FROM cover_lookup_albums WHERE lookup_id = ?)"
            " WHERE id = ?",
            (bool(found), found is None, lookup, lookup),
        )


def _failed(db: Database, lookup: int) -> float:
    """Count a failure, and return how long to wait after so many in a row."""
    with db.write() as conn:
        rows = conn.execute(
            "UPDATE cover_lookup SET failures = failures + 1 WHERE id = ? RETURNING failures",
            (lookup,),
        ).fetchall()
    failures = rows[0]["failures"] if rows else 1
    return WAITS[min(failures, len(WAITS)) - 1]


def _end(db: Database, lookup: int) -> None:
    """End this one, but not one that was started in its place."""
    with db.write() as conn:
        conn.execute("UPDATE cover_lookup SET running = 0 WHERE id = ?", (lookup,))


def _look(ctx: JobContext, key: str, providers: ProviderService) -> bool | TryLater:
    if found_nothing_lately(ctx.db, key):
        return False
    try:
        return fetch_cover(ctx, key, providers)
    except Exception as error:  # one album must not end the lookup
        log.warning("the cover lookup of an album failed (%s)", type(error).__name__)
        return TryLater(0.0)


def run_lookup(ctx: JobContext, key: str) -> None:
    """Look for the covers of the next albums, for up to PART_SECONDS and one album more."""
    with ctx.db.read() as conn:
        lookup = _running(conn)
    if lookup is None:
        return
    if not ctx.settings.providers_enabled:  # turned off since it was started
        _end(ctx.db, lookup)
        return

    def check() -> None:
        ctx.yield_to_foreground()
        with ctx.db.read() as conn:
            if _running(conn) != lookup:
                raise _Stopped

    providers = ProviderService(ctx.db, ctx.settings, patient=True, check=check)
    end: float | None = None
    try:
        while True:
            check()
            # One album at least, so that every part gets further.
            if end is None:
                end = time.monotonic() + PART_SECONDS
            elif time.monotonic() > end:
                ctx.jobs.add(KIND, KEY)  # after the jobs that wait now
                return
            # Without the files, albums with a cover of their own seem to lack one.
            if not _available(ctx.settings.music_dir):
                raise RetryLater(AWAY_SECONDS)
            taken = _take(ctx.db, lookup)
            if taken is None:
                _end(ctx.db, lookup)
                return
            album, tries = taken
            if tries >= MOST_TRIES:
                _done(ctx.db, lookup, album, None)
                continue
            result = _look(ctx, album, providers)
            if isinstance(result, TryLater):
                wait = max(result.seconds, _failed(ctx.db, lookup))
                check()  # a lookup that was started in its place need not wait
                raise RetryLater(wait)
            _done(ctx.db, lookup, album, result)
    except _Stopped:
        return
