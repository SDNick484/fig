"""Tell which new file is a track that was moved, so that its history follows it.

A new path takes over the track of a file that is gone when exactly one such track
has the same content key, or else exactly one has the same tags. Where there is any
doubt the file becomes a new track, because a wrong match would mix two histories.
"""

import hashlib
import sqlite3
from collections import Counter
from collections.abc import Iterable, Mapping
from pathlib import Path

from fig.library.types import FileTags

_EDGE = 64 * 1024
_LENGTH_TOLERANCE_MS = 2000


def content_key(path: Path, size: int) -> str:
    """BLAKE2b of the size, and the first and the last 64 KiB. They overlap in a small file."""
    digest = hashlib.blake2b(size.to_bytes(8, "little"), digest_size=32)
    with path.open("rb") as file:
        digest.update(file.read(_EDGE))
        file.seek(max(0, size - _EDGE))
        digest.update(file.read(_EDGE))
    return digest.hexdigest()


class GoneTracks:
    """The tracks whose file is known to be gone, which a new path may take over."""

    def __init__(self, ids: Iterable[int]) -> None:
        self.ids = set(ids)

    def with_key(self, conn: sqlite3.Connection, key: str) -> int | None:
        """The only one with this content, or None."""
        if not self.ids:
            return None
        rows = conn.execute("SELECT id FROM tracks WHERE content_key = ?", (key,))
        found = [row["id"] for row in rows if row["id"] in self.ids]
        return found[0] if len(found) == 1 else None

    def with_tags(self, conn: sqlite3.Connection, tags: FileTags) -> list[int]:
        """All with the same artist, album, title, and track number, and about the same length.

        A file without an artist or a length matches nothing. Its title may be no
        more than a file name, such as "01".
        """
        if not self.ids or not tags.artist or not tags.title or tags.length_ms is None:
            return []
        rows = conn.execute(
            "SELECT id FROM tracks WHERE artist = ? AND album = ? AND title = ?"
            " AND track_no IS ? AND abs(length_ms - ?) <= ?",
            (
                tags.artist,
                tags.album,
                tags.title,
                tags.track_no,
                tags.length_ms,
                _LENGTH_TOLERANCE_MS,
            ),
        )
        return [row["id"] for row in rows if row["id"] in self.ids]


def match_by_tags(
    conn: sqlite3.Connection, gone: GoneTracks, files: Mapping[str, FileTags]
) -> dict[str, int]:
    """The track that each path takes over, for the paths that take over one.

    Both sides must be alone: one file with two such tracks, and two files with one
    such track, are all left out.
    """
    options = {path: gone.with_tags(conn, tags) for path, tags in files.items()}
    suitors = Counter(track for tracks in options.values() for track in tracks)
    return {
        path: tracks[0]
        for path, tracks in options.items()
        if len(tracks) == 1 and suitors[tracks[0]] == 1
    }
