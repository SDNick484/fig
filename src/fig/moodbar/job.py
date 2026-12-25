"""The jobs that build moodbars, one for a track and one that adds the rest."""

import os
from pathlib import Path

from fig.jobs.worker import JobContext, RetryLater
from fig.library.tags import read_tags
from fig.moodbar import store
from fig.moodbar.builder import build_moodbar
from fig.moodbar.decode import DecodeError

AWAY_SECONDS = 300.0  # before looking again for a library that is away
BATCH = 50


def _available(root: Path) -> bool:
    """False for a root that cannot be listed or is empty, as a mount point without its share."""
    try:
        with os.scandir(root) as entries:
            return next(entries, None) is not None
    except OSError:
        return False


def _build(ctx: JobContext, path: str, sample_rate: int | None) -> bytes:
    root = ctx.settings.music_dir
    sidecar = store.read_sidecar(root, path)
    if sidecar is not None:
        return sidecar
    file = store.library_file(root, path)
    if file is None:
        raise DecodeError("not a readable file inside the library")
    rate = sample_rate or read_tags(file).sample_rate
    if not rate:
        raise DecodeError("unknown sample rate")
    return build_moodbar(file, rate, ctx.yield_to_foreground)


def run_moodbar(ctx: JobContext, key: str) -> None:
    """Build and store the moodbar of one track. `key` is its id."""
    track_id = int(key)
    stored = store.look_up(ctx.db, track_id)
    # A request can add the job again just as it ends.
    if stored is None or stored.missing or stored.data is not None:
        return
    root = ctx.settings.music_dir
    if not _available(root):
        raise RetryLater(AWAY_SECONDS)
    with ctx.db.read() as conn:
        row = conn.execute(
            "SELECT path, sample_rate FROM tracks WHERE id = ?", (track_id,)
        ).fetchone()
    store.begin(ctx.db, track_id, stored.content_key)
    ctx.yield_to_foreground()
    try:
        data = _build(ctx, row["path"], row["sample_rate"])
    except Exception:
        if not _available(root):
            raise RetryLater(AWAY_SECONDS) from None
        raise
    store.put(ctx.db, track_id, stored.content_key, data)


def _fill_features(ctx: JobContext) -> None:
    """For moodbars built before there were features. No music is read."""
    after = 0
    while (last := store.fill_features(ctx.db, after)) is not None:
        after = last
        ctx.yield_to_foreground()


def run_backfill(ctx: JobContext, key: str) -> None:
    """Fill in the features that stored moodbars lack, then add jobs for untried tracks.

    Jobs are added for up to BATCH tracks, and for itself again while more remain.

    At the same priority the queue is first in, first out, so it runs again only
    after the jobs that it added. A track whose build failed has been tried, and
    is left alone until its file changes.
    """
    _fill_features(ctx)
    if not _available(ctx.settings.music_dir):
        raise RetryLater(AWAY_SECONDS)
    with ctx.db.read() as conn:
        ids = [
            row["id"]
            for row in conn.execute(
                "SELECT id FROM tracks t WHERE missing_since IS NULL"
                " AND NOT EXISTS (SELECT 1 FROM moodbars m"
                "  WHERE m.track_id = t.id AND m.content_key = t.content_key)"
                " AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.kind = ?"
                "  AND j.key = CAST(t.id AS TEXT) AND j.state != 'failed')"
                " ORDER BY id LIMIT ?",
                (store.KIND, BATCH + 1),
            )
        ]
    for track_id in ids[:BATCH]:
        ctx.yield_to_foreground()
        ctx.jobs.add(store.KIND, str(track_id))
    if len(ids) > BATCH:
        ctx.jobs.add(store.BACKFILL_KIND, key)
