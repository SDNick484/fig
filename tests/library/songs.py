"""Libraries that cost nothing: a file of JSON stands for a song, and holds its tags."""

import json
import os
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

from fig.db import Database
from fig.library.scanner import ScanResult
from fig.library.tags import UnreadableFile
from fig.library.types import FileTags


def write_song(path: Path, padding: int = 0, **tags: object) -> None:
    """Write a song. `padding` changes the content and nothing else."""
    path.parent.mkdir(parents=True, exist_ok=True)
    values = {"title": path.stem, "artist": "Alex", "album": "", "length_ms": 1000} | tags
    path.write_text(json.dumps(values) + " " * padding)


def read_song(path: Path) -> FileTags:
    try:
        tags = FileTags(**json.loads(path.read_text()))
    except OSError as error:
        raise UnreadableFile(error.strerror) from error
    except ValueError as error:
        raise UnreadableFile("damaged audio file") from error
    artist = tags.album_artist or tags.artist
    return replace(tags, effective_album_artist=artist, effective_original_year=tags.year)


class Reads:
    """Stands in for the tag reader, and remembers what it was asked to read."""

    def __init__(self, root: Path) -> None:
        self.root = root
        self.paths: list[str] = []
        self.before: Callable[[str], None] = lambda path: None

    def __call__(self, path: Path) -> FileTags:
        name = os.fspath(path.relative_to(self.root))
        self.paths.append(name)
        self.before(name)
        return read_song(path)

    def take(self) -> list[str]:
        """What was read since the last call."""
        paths, self.paths = self.paths, []
        return paths


def counts(result: ScanResult) -> tuple[int, int, int, int]:
    return result.added, result.changed, result.moved, result.missing


def tracks(db: Database, columns: str = "*") -> dict[str, dict[str, object]]:
    """All rows by path."""
    with db.read() as conn:
        rows = conn.execute(f"SELECT path, {columns} FROM tracks ORDER BY path")  # noqa: S608
        return {row["path"]: dict(row) for row in rows}


def ids(db: Database) -> dict[str, object]:
    return {path: row["id"] for path, row in tracks(db, "id").items()}


def missing(db: Database) -> set[str]:
    return {p for p, row in tracks(db, "missing_since").items() if row["missing_since"] is not None}
