"""Rows for tests. Call these inside `with db.write() as conn`."""

import itertools
import sqlite3
import time
from dataclasses import asdict
from pathlib import PurePosixPath

from fig.library.types import FileTags

_numbers = itertools.count(1)


def make_track(conn: sqlite3.Connection, **overrides: object) -> int:
    """Add a track and return its id. Any column of `tracks` may be given.

    Unless overridden, `directory` follows `path` ("" at the library root), and
    each effective column follows the plain ones, as a scan would fill it.
    """
    number = next(_numbers)
    row: dict[str, object] = {
        **asdict(FileTags(title=f"Track {number:06}")),
        "path": f"track-{number:06}.flac",
        "size": 1000,
        "mtime_ns": 1_000_000_000,
        "content_key": f"key-{number}",
        "added_at": 1_000_000,
        "missing_since": None,
        "read_error": "",
        "compilation_detected": False,
        **overrides,
    }
    parent = str(PurePosixPath(str(row["path"])).parent)
    derived = {
        "directory": "" if parent == "." else parent,
        "effective_album_artist": row["album_artist"] or row["artist"],
        "effective_original_year": (
            row["year"] if row["original_year"] is None else row["original_year"]
        ),
        "compilation_effective": bool(row["compilation_tag"] or row["compilation_detected"]),
    }
    for column, value in derived.items():
        if column not in overrides:
            row[column] = value
    columns = ", ".join(row)
    marks = ", ".join("?" * len(row))
    cursor = conn.execute(
        f"INSERT INTO tracks ({columns}) VALUES ({marks})",  # noqa: S608
        list(row.values()),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid


def make_profile(conn: sqlite3.Connection, name: str = "Alex") -> int:
    cursor = conn.execute(
        "INSERT INTO profiles (name, color, created_at) VALUES (?, ?, ?)",
        (name, "#4f9a94", int(time.time())),
    )
    assert cursor.lastrowid is not None
    return cursor.lastrowid
