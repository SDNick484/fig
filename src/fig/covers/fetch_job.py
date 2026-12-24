"""The job that asks the cover providers for an album that lacks a cover.

There is one job per album, keyed by the album and the artist it is grouped by.
"Nothing found" is remembered in provider_cache as long as a provider's own, so
that the covers route does not add the job again each time a page is shown.
"""

import json
import logging
import sqlite3
import threading
from contextlib import closing
from dataclasses import replace

from fig.context_music import _GROUP_ARTIST
from fig.covers.local import cover_for, set_cover
from fig.covers.store import BadImage, CoverStore
from fig.db import Database
from fig.jobs.queue import JobQueue
from fig.jobs.worker import JobContext, RetryLater
from fig.providers.base import Found, NotFound, TryLater, track_query
from fig.providers.cache import ProviderCache
from fig.providers.service import ProviderService

log = logging.getLogger(__name__)

KIND = "cover"
PRIORITY = 10
# Nothing waits for a cover, and an album that always gets an error must not ask each minute.
RETRY_SECONDS = 3600.0
_NOTHING = "cover-job"  # the name "nothing found" is filed under, apart from any provider

# Two requests at once must not both add the job: adding a running one runs it again.
_adding = threading.Lock()


def want_cover(jobs: JobQueue, db: Database, conn: sqlite3.Connection, track_id: int) -> None:
    """Add the job for the track's album, unless it is there or found nothing lately.

    A job that failed for good stays failed. Call it only with providers turned on.
    """
    row = conn.execute(
        f"SELECT album, {_GROUP_ARTIST} AS group_artist FROM tracks"  # noqa: S608
        " WHERE id = ? AND missing_since IS NULL",
        (track_id,),
    ).fetchone()
    if row is None or not row["album"].strip() or not row["group_artist"].strip():
        return
    key = album_key(row["album"], row["group_artist"])
    with _adding:
        # The job first: it records that nothing was found before it leaves the queue.
        if jobs.get(KIND, key) is None and not found_nothing_lately(db, key):
            jobs.add(KIND, key, PRIORITY)


def album_key(album: str, group_artist: str) -> str:
    # JSON keeps the two apart, whatever characters they hold.
    return json.dumps([album, group_artist])


def found_nothing_lately(db: Database, key: str) -> bool:
    return ProviderCache(db).get(_NOTHING, key) is not None


def all_found_nothing_lately(db: Database) -> set[str]:
    """The keys of all such albums, for when many are asked about."""
    return ProviderCache(db).not_found(_NOTHING)


def run(ctx: JobContext, key: str) -> None:
    if not ctx.settings.providers_enabled:
        return
    result = fetch_cover(ctx, key, ProviderService(ctx.db, ctx.settings))
    if isinstance(result, TryLater):
        raise RetryLater(max(result.seconds, RETRY_SECONDS))


def fetch_cover(ctx: JobContext, key: str, providers: ProviderService) -> bool | TryLater:
    """Give the album's cover to each of its tracks that has none. True if one was fetched.

    If every track has one by now, no provider is asked.
    """
    album, artist = json.loads(key)
    store = CoverStore(ctx.settings.data_dir / "covers", ctx.settings.music_dir)
    with closing(ctx.db.connect()) as conn:
        rows = conn.execute(
            "SELECT id, mb_release_id, mb_release_group_id FROM tracks"  # noqa: S608
            f" WHERE album = ? AND {_GROUP_ARTIST} = ? AND +missing_since IS NULL"
            " ORDER BY coalesce(disc_no, 1), track_no IS NULL, track_no, path",
            (album, artist),
        ).fetchall()
        lacking = []
        for row in rows:
            ctx.yield_to_foreground()
            if cover_for(conn, store, row["id"]) is None:
                lacking.append(row["id"])
        if not lacking:
            return False
        query = track_query(conn, lacking[0])
        assert query is not None  # noqa: S101 (rows of tracks are never deleted)
        query = replace(
            query,
            mb_release_id=next((r["mb_release_id"] for r in rows if r["mb_release_id"]), ""),
            mb_release_group_id=next(
                (r["mb_release_group_id"] for r in rows if r["mb_release_group_id"]), ""
            ),
        )

        result = providers.lookup("cover", query)
        if isinstance(result, TryLater):
            return result
        found, source = None, ""
        if isinstance(result, Found):
            source = result.value.source
            try:
                found = store.put(result.value.data)
            except BadImage as error:
                log.warning("unusable fetched cover: %s", error)
        if found is None:
            ProviderCache(ctx.db).put(_NOTHING, key, NotFound())
            return False
        for track_id in lacking:
            set_cover(conn, track_id, found, source)
    return True
