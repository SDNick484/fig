"""The job that sends a profile's plays. There is one per profile, keyed by its id.

A job for each profile means that one listener's trouble does not delay another's. When to
try again is stored with the account, so that asking for the job early does no harm.
"""

import logging
import time
from collections.abc import Callable

from fig.config import Settings
from fig.db import Database
from fig.jobs.queue import JobQueue
from fig.jobs.worker import JobContext, RetryLater
from fig.listenbrainz import accounts
from fig.listenbrainz.client import (
    MOST_LISTEN_BYTES,
    ListenBrainz,
    TooManyRequests,
    connect_to_network,
)
from fig.providers.http import Unavailable

log = logging.getLogger(__name__)

KIND = "listenbrainz"
PRIORITY = 10  # as for a scan or a cover, so that they take turns
MOST_PLAYS = 500  # in one request, of the 1,000 allowed
MOST_BYTES = 5_000_000
PART_SECONDS = 60.0  # then other jobs get their turn


def want_sending(jobs: JobQueue, db: Database, settings: Settings, profile_id: int) -> None:
    """Send what waits, now or as soon as the account's retry delay is over.

    Not inside a db.write() block. Does nothing for a profile without an account.
    """
    if not settings.providers_enabled:
        return
    with db.read() as conn:
        account = accounts.load(conn, profile_id)
    if account is None or account.refused:
        return
    # The queue's own delay may be left over from a token that was replaced.
    jobs.hurry(KIND, str(profile_id))
    jobs.add(KIND, str(profile_id), PRIORITY)


def want_all_sending(jobs: JobQueue, db: Database, settings: Settings) -> None:
    """When the server starts: plays may wait from a time when providers were off."""
    with db.read() as conn:
        profiles = accounts.connected_profiles(conn)
    for profile_id in profiles:
        want_sending(jobs, db, settings, profile_id)


def run(ctx: JobContext, key: str) -> None:
    if ctx.settings.providers_enabled:
        send_plays(ctx, int(key), connect_to_network(ctx.db, ctx.settings))


def send_plays(
    ctx: JobContext,
    profile_id: int,
    listenbrainz: ListenBrainz,
    now: Callable[[], float] = time.time,
    clock: Callable[[], float] = time.monotonic,
) -> None:
    """Send plays until none wait, oldest first.

    The account is read again before each request, because the listener may have replaced
    or removed it. A play is recorded only after the answer, so if this is cut off in
    between, it goes out again with the same start time.
    """
    db = ctx.db
    began = clock()
    # The next so many plays are known to include one that they do not take. The half that is
    # tried next is either fine, and then it is in the other, or is halved again.
    suspects = 0
    while True:
        ctx.yield_to_foreground()
        with db.read() as conn:
            account = accounts.load(conn, profile_id)
            if account is None or account.refused:
                return
            if wait := account.wait(now()):
                raise RetryLater(wait)
            limit = max(1, suspects // 2) if suspects else MOST_PLAYS
            plays = accounts.next_plays(conn, account, limit)
        if not plays:
            return
        if not suspects and clock() - began > PART_SECONDS:
            ctx.jobs.add(KIND, str(profile_id), PRIORITY)  # once more, behind the others
            return

        batch: list[tuple[str, bytes]] = []
        too_large: list[str] = []
        size = 0
        for play in plays:
            listen = play.listen()
            if len(listen) > MOST_LISTEN_BYTES:
                too_large.append(play.event_id)
                continue
            size += len(listen) + 1
            if batch and size > MOST_BYTES:
                break
            batch.append((play.event_id, listen))
        if too_large:
            # Not worth a request, and one far too large might never get an answer.
            log.warning("%d plays are too large for ListenBrainz", len(too_large))
            with db.write() as conn:
                accounts.record(conn, account, too_large, None)
        if not batch:
            continue

        sent = [event_id for event_id, _ in batch]
        try:
            answer = listenbrainz.submit(account.token, [listen for _, listen in batch])
        except TooManyRequests as pause:
            with db.write() as conn:
                accounts.pause(conn, account, now() + pause.seconds)
            continue  # to wait, or to go on at once with an account that is new
        except Unavailable as problem:
            log.warning("ListenBrainz: try later (%s)", problem.reason)
            with db.write() as conn:
                accounts.failed(conn, account, now())
            continue
        if answer == "token":
            log.warning("ListenBrainz refused the token of profile %d", profile_id)
            with db.write() as conn:
                accounts.refuse(conn, account)
        elif answer == "listens" and len(sent) > 1:
            suspects = len(sent)
        else:
            taken = answer == "ok"
            if not taken:
                log.warning("ListenBrainz does not take one of the plays")
            with db.write() as conn:
                accounts.record(conn, account, sent, int(now()) if taken else None)
                accounts.answered(conn, account)
            suspects = max(0, suspects - len(sent)) if taken else 0
