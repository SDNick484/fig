"""The job that asks which artists are similar to one, keyed by the id of a track of theirs.

The answer goes to the provider cache, where fig.similar.artists reads it. Only a pick of
similar songs adds these jobs, for the artists of its starting songs. The switch is looked
at again before each request, so turning it off also stops what waits or runs.
"""

import json
import sqlite3
from collections.abc import Iterable

from fig.jobs.worker import JobContext, RetryLater
from fig.providers.base import TryLater
from fig.providers.service import ProviderService
from fig.similar.artists import queries, switched_on
from fig.text import fold

KIND = "similar_artists"
PRIORITY = 10  # as for a scan or a cover, so that they take turns
MOST_WAITING = 50  # of one playlist's artists
RETRY_SECONDS = 3600.0  # at least, as for a cover


class _SwitchedOff(BaseException):
    """Not an Exception, so that it does not count as a provider that failed."""


def waiting(conn: sqlite3.Connection, lacking: Iterable[int]) -> tuple[bool, list[str]]:
    """Whether any of these tracks' artists waits for an answer, and the jobs to add.

    One whose job failed for good does not wait, and is not asked about again.
    """
    keys = [str(track_id) for track_id in lacking]
    states = {
        row["key"]: row["state"]
        for row in conn.execute(
            "SELECT key, state FROM jobs"
            " WHERE kind = ? AND key IN (SELECT value FROM json_each(?))",
            (KIND, json.dumps(keys)),
        )
    }
    wait = [key for key in keys if states.get(key) != "failed"]
    # Those that have a job count too, so that a long list does not fill the queue.
    return bool(wait), [key for key in wait[:MOST_WAITING] if key not in states]


def run(ctx: JobContext, key: str) -> None:
    def check() -> None:
        ctx.yield_to_foreground()
        with ctx.db.read() as conn:
            if not switched_on(conn):
                raise _SwitchedOff

    if not ctx.settings.providers_enabled:
        return
    try:
        check()
        with ctx.db.read() as conn:
            row = conn.execute("SELECT artist FROM tracks WHERE id = ?", (int(key),)).fetchone()
            name = "" if row is None else fold(row["artist"]) or ""
            query = queries(conn, [name] if name else []).get(name)
        if query is None:  # retagged since, or now two artists have this name
            return
        providers = ProviderService(ctx.db, ctx.settings, patient=True, check=check)
        result = providers.lookup("similar", query)
    except _SwitchedOff:
        return
    if isinstance(result, TryLater):
        raise RetryLater(max(result.seconds, RETRY_SECONDS))
