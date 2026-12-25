"""Stored moodbars, and the .mood files that may lie beside tracks.

A row is written when a build begins, with no data, and filled when it succeeds.
So a row with the track's present content_key says that this file has been tried,
also after the build failed. A row with another key is out of date: it is never
served, and the track counts as untried.

The features of the data are stored with it, see fig/moodbar/features.py.
"""

import os
import stat
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from fig.db import Database
from fig.moodbar.features import features

# The job kinds. A moodbar job's key is the track id.
KIND = "moodbar"
BACKFILL_KIND = "moodbar_backfill"

# The largest .mood file that is read. A moodbar normally has 3000 bytes.
MOST_BYTES = 30_000

# How many moodbars get their features in one write.
FILL_BATCH = 500


@dataclass(frozen=True, slots=True)
class Stored:
    content_key: str  # the track's, now
    missing: bool
    tried: bool  # a build of this content_key has begun
    data: bytes | None  # of this content_key


def look_up(db: Database, track_id: int) -> Stored | None:
    """The track and its moodbar. None for an unknown track."""
    with db.read() as conn:
        row = conn.execute(
            "SELECT t.content_key, t.missing_since, m.track_id AS tried, m.data"
            " FROM tracks t LEFT JOIN moodbars m"
            " ON m.track_id = t.id AND m.content_key = t.content_key WHERE t.id = ?",
            (track_id,),
        ).fetchone()
    if row is None:
        return None
    return Stored(
        row["content_key"],
        row["missing_since"] is not None,
        row["tried"] is not None,
        row["data"],
    )


def begin(db: Database, track_id: int, content_key: str) -> None:
    with db.write() as conn:
        conn.execute(
            "INSERT INTO moodbars (track_id, content_key) VALUES (?, ?) ON CONFLICT (track_id)"
            " DO UPDATE SET content_key = excluded.content_key,"
            " data = NULL, features = NULL",
            (track_id, content_key),
        )


def put(db: Database, track_id: int, content_key: str, data: bytes) -> None:
    summary = features(data)
    with db.write() as conn:
        conn.execute(
            "UPDATE moodbars SET data = ?, features = ? WHERE track_id = ? AND content_key = ?",
            (data, summary, track_id, content_key),
        )


def fill_features(db: Database, after: int) -> int | None:
    """Work out the features of the next FILL_BATCH moodbars that have none.

    Looks from the track id after `after`. Returns the last id of the batch, or None
    when there was nothing left. The write is only for storing them.
    """
    with db.read() as conn:
        rows = conn.execute(
            "SELECT track_id, data FROM moodbars"
            " WHERE track_id > ? AND data IS NOT NULL AND features IS NULL"
            " ORDER BY track_id LIMIT ?",
            (after, FILL_BATCH),
        ).fetchall()
    if not rows:
        return None
    changes = [(features(row["data"]), row["track_id"], row["data"]) for row in rows]
    with db.write() as conn:
        # Not one that was built again meanwhile.
        conn.executemany(
            "UPDATE moodbars SET features = ? WHERE track_id = ? AND data = ?", changes
        )
    last: int = rows[-1]["track_id"]
    return last


def library_file(root: Path, path: str) -> Path | None:
    """The regular file at `path`, if it is inside the library, also through links.

    None if there is none, or if it cannot be looked at.
    """
    try:
        root = root.resolve()
        file = (root / path).resolve()
        if file.is_relative_to(root) and stat.S_ISREG(file.stat().st_mode):
            return file
    except (OSError, RuntimeError):  # RuntimeError: a loop of links
        pass
    return None


def read_sidecar(root: Path, path: str) -> bytes | None:
    """The `.<name>.mood` or `<name>.mood` beside the track at `path`, if it is usable."""
    track = PurePosixPath(path)
    for name in (f".{track.stem}.mood", f"{track.stem}.mood"):
        file = library_file(root, str(track.with_name(name)))
        if file is None:
            continue
        try:
            # Without blocking, in case a pipe took the file's place just now.
            descriptor = os.open(file, os.O_RDONLY | os.O_NONBLOCK)
            with os.fdopen(descriptor, "rb") as opened:
                data = opened.read(MOST_BYTES + 1)
        except OSError:
            continue
        if data and len(data) <= MOST_BYTES and len(data) % 3 == 0:
            return data
    return None
