"""The library scan: bring the tracks table in line with the files.

The library is a network share, which can be slow, or go away at any moment. The rules
that keep that from hiding tracks, or from mixing up their history:

- A track is only marked missing after its folder was listed without it, in a walk of
  the whole library, and only if the same library is still there after all the reading.
- A folder or file that could not be looked at is uncertain. Nothing about it changes.
- A library that is away, or has no audio at all while there are tracks, ends the scan
  with nothing marked. The next scan goes on from there.
- When most of the library is gone at once, the scan after this one decides.

A scan may take more than one job. Every job walks the library again, which opens no
file, and skips what an earlier one has read. What it has read, and the counts, are
committed together, so a job may be cut off anywhere.
"""

import errno
import json
import logging
import os
import sqlite3
import stat
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Literal

from fig.db import Database
from fig.jobs.worker import JobContext
from fig.library.after_scan import AFTER_SCAN
from fig.library.compilations import recompute_compilations
from fig.library.identity import GoneTracks, content_key, match_by_tags
from fig.library.scans import KEY, KIND, PRIORITY, ScanError
from fig.library.tags import AUDIO_EXTENSIONS, UnreadableFile, read_tags
from fig.library.types import FileTags

log = logging.getLogger(__name__)

BATCH = 200
# A job is stopped after 15 minutes, so it ends by itself before that. Pauses do not count.
JOB_SECONDS = 10 * 60.0
# After a walk that took nearly all of that, read files for this long at least.
READ_SECONDS = 2 * 60.0
# This many tracks gone in one scan, and more than half of all, are not believed at once.
LARGE_LOSS = 50

_LARGEST_INTEGER = 2**63 - 1  # in SQLite. A strange clock can set a time beyond it.
_TAG_COLUMNS = [each.name for each in fields(FileTags)]


@dataclass(frozen=True, slots=True)
class ScanResult:
    """What a scan did so far, over all of its jobs. "partial" means that another job follows."""

    outcome: Literal["finished", "partial", "unavailable"]
    added: int = 0
    changed: int = 0
    moved: int = 0
    missing: int = 0
    errors: tuple[ScanError, ...] = ()


class LibraryAway(Exception):
    """The library cannot be read now."""


class _Clock:
    """The time this job has run, without the pauses for a transcode."""

    def __init__(self, ctx: JobContext) -> None:
        self._ctx = ctx
        self._began = time.monotonic()

    def rest(self) -> None:
        """Wait while a transcode runs. Never call this inside a db.write() block."""
        before = time.monotonic()
        self._ctx.yield_to_foreground()
        self._began += time.monotonic() - before

    def elapsed(self) -> float:
        return time.monotonic() - self._began


# --- The walk ----------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Stamp:
    """What shows that a file has changed."""

    size: int
    mtime_ns: int


@dataclass(slots=True)
class _Walk:
    root: tuple[int, int]
    files: dict[str, _Stamp] = field(default_factory=dict)
    # Folders and files that could not be looked at.
    uncertain: set[str] = field(default_factory=set)
    errors: list[ScanError] = field(default_factory=list)


def _identity(root: Path) -> tuple[int, int]:
    """Differs between a mounted share and the empty folder it was mounted on."""
    status = root.stat()
    return status.st_dev, status.st_ino


def _check_library(root: Path, identity: tuple[int, int]) -> None:
    """Raise LibraryAway unless the root can be listed and is still the same folder."""
    try:
        with os.scandir(root) as entries:
            next(entries, None)
        if _identity(root) == identity:
            return
    except OSError as error:
        raise LibraryAway(_reason(error)) from error
    raise LibraryAway("it was unmounted during the scan")


def _directory(path: str) -> str:
    return path.rpartition("/")[0]


def _reason(error: OSError) -> str:
    return error.strerror or "read error"


def _shown(path: str) -> str:
    """The path as text that can be stored, whatever bytes are in it."""
    return os.fsencode(path).decode("utf-8", "backslashreplace")


def _is_text(name: str) -> bool:
    try:
        name.encode()
    except UnicodeEncodeError:
        return False
    return True


def _linked_file(path: str, real_root: str) -> os.stat_result | None:
    """The status of the file that a link leads to, or None if it leads out or nowhere."""
    try:
        target = os.path.realpath(path, strict=True)
        if os.path.commonpath([target, real_root]) != real_root:
            return None
        return os.stat(target)
    except OSError as error:
        if error.errno in (errno.ENOENT, errno.ENOTDIR, errno.ELOOP):
            return None
        raise


def _walk(root: Path, rest: Callable[[], None]) -> _Walk:
    """Every audio file, with paths below the root, in a fixed order. Opens no file.

    Links to files inside the library are followed. Links to folders never are: inside
    the library the folder is found under its own name, and a circle has no end.
    """
    try:
        real_root = os.path.realpath(root, strict=True)
        walk = _Walk(_identity(root))
    except OSError as error:
        raise LibraryAway(_reason(error)) from error
    folders = [""]
    while folders:
        rest()
        folder = folders.pop()
        try:
            with os.scandir(root / folder) as listing:
                entries = sorted(listing, key=lambda entry: entry.name)
        except OSError as error:
            if not folder:
                raise LibraryAway(_reason(error)) from error
            walk.uncertain.add(folder)
            walk.errors.append(ScanError(folder, f"cannot list the folder: {_reason(error)}"))
            continue
        inner: list[str] = []
        for entry in entries:
            if entry.name.startswith("."):
                continue
            rest()
            path = f"{folder}/{entry.name}" if folder else entry.name
            _look_at(entry, path, real_root, walk, inner)
        folders.extend(reversed(inner))
    return walk


def _look_at(
    entry: os.DirEntry[str], path: str, real_root: str, walk: _Walk, folders: list[str]
) -> None:
    is_audio = os.path.splitext(entry.name)[1].lower() in AUDIO_EXTENSIONS
    is_folder = False
    status: os.stat_result | None = None
    try:
        if entry.is_symlink():
            status = _linked_file(entry.path, real_root) if is_audio else None
        elif entry.is_dir(follow_symlinks=False):
            is_folder = True
        elif is_audio:
            status = entry.stat(follow_symlinks=False)
    except OSError as error:
        walk.uncertain.add(path)
        # It may just have been deleted. The next scan will tell.
        if not isinstance(error, FileNotFoundError):
            walk.errors.append(ScanError(_shown(path), _reason(error)))
        return
    if not is_folder and (status is None or not stat.S_ISREG(status.st_mode)):
        return
    if not _is_text(entry.name):
        walk.errors.append(ScanError(_shown(path), "the name is not valid UTF-8"))
    elif is_folder:
        folders.append(path)
    elif status is not None:
        walk.files[path] = _Stamp(status.st_size, min(status.st_mtime_ns, _LARGEST_INTEGER))


def _uncertain(walk: _Walk) -> Callable[[str], bool]:
    """Whether a path is one, or is below one, that could not be looked at."""

    def check(path: str) -> bool:
        while path and walk.uncertain:
            if path in walk.uncertain:
                return True
            path = _directory(path)
        return False

    return check


# --- Reading files -----------------------------------------------------------


@dataclass(frozen=True, slots=True)
class _Read:
    """One file that was opened. Exactly one of tags, damage, and trouble is set."""

    path: str
    stamp: _Stamp
    key: str = ""
    tags: FileTags | None = None
    damage: str = ""  # not audio, and it stays so until the file changes
    trouble: str = ""  # could not be read, which says nothing about its content


def _could_not_read(error: BaseException | None) -> bool:
    """Whether the system failed to read, rather than the parser to understand.

    The parsers wrap such errors in their own. EINVAL is a damaged file that sends a
    parser to a place before its start.
    """
    seen: set[int] = set()
    waiting = [error]
    while waiting:
        each = waiting.pop()
        if each is None or id(each) in seen:
            continue
        seen.add(id(each))
        if isinstance(each, OSError) and each.errno not in (None, errno.EINVAL):
            return True
        waiting += [each.__cause__, each.__context__]
    return False


def _was_deleted(file: Path) -> bool:
    try:
        file.lstat()
    except FileNotFoundError:
        return True
    except OSError:
        pass
    return False


def _read(root: Path, identity: tuple[int, int], path: str, stamp: _Stamp) -> _Read | None:
    """Read one file, or None if it is no longer there."""
    file = root / path
    tags, damage = None, ""
    try:
        try:
            tags = read_tags(file)
        except UnreadableFile as error:
            if _could_not_read(error):
                raise
            damage = str(error)
        # After the tags: a parser may take a failing disk for a file without tags, and
        # then this fails too.
        key = content_key(file, stamp.size)
    except (UnreadableFile, OSError) as error:
        _check_library(root, identity)
        if _was_deleted(file):
            return None
        reason = _reason(error) if isinstance(error, OSError) else str(error)
        return _Read(path, stamp, trouble=reason)
    return _Read(path, stamp, key, tags, damage)


# --- The scan ----------------------------------------------------------------


def run_scan(ctx: JobContext, key: str) -> None:
    """The job handler."""
    scan(ctx)


def scan(ctx: JobContext) -> ScanResult:
    """Scan, or go on with a scan that is not finished.

    If there is more to read than fits in one job, it adds the job again.
    """
    try:
        result = _Scan(ctx).run()
    except LibraryAway as away:
        log.warning("the library is unavailable: %s", away)
        with ctx.db.write() as conn:
            scan_id = _unfinished(conn)
            conn.execute("UPDATE scans SET state = 'unavailable' WHERE id = ?", (scan_id,))
            result = _result(conn, scan_id, "unavailable")
    if result.outcome == "partial":
        ctx.jobs.add(KIND, KEY, PRIORITY)
    elif result.outcome == "finished":
        for kind in AFTER_SCAN:
            ctx.jobs.add(kind, "")
    log.info(
        "library scan %s: %d added, %d changed, %d moved, %d missing, %d errors",
        result.outcome,
        result.added,
        result.changed,
        result.moved,
        result.missing,
        len(result.errors),
    )
    return result


def _unfinished(conn: sqlite3.Connection) -> int:
    """The id of the scan to go on with, which may be new."""
    row = conn.execute("SELECT id FROM scans WHERE state != 'finished'").fetchone()
    if row is None:
        row = conn.execute("INSERT INTO scans (state) VALUES ('running') RETURNING id").fetchone()
    return int(row["id"])


def _result(
    conn: sqlite3.Connection,
    scan_id: int,
    outcome: Literal["finished", "partial", "unavailable"],
) -> ScanResult:
    row = conn.execute(
        "SELECT added, changed, moved, missing FROM scans WHERE id = ?", (scan_id,)
    ).fetchone()
    errors = conn.execute(
        "SELECT path, message FROM scan_errors WHERE scan_id = ? ORDER BY path", (scan_id,)
    )
    return ScanResult(
        outcome,
        row["added"],
        row["changed"],
        row["moved"],
        row["missing"],
        tuple(ScanError(error["path"], error["message"]) for error in errors),
    )


class _Scan:
    """One job's part of a scan."""

    def __init__(self, ctx: JobContext) -> None:
        self._db: Database = ctx.db
        self._root = ctx.settings.music_dir
        self._clock = _Clock(ctx)
        self._id = 0
        self._tracks: dict[str, int] = {}  # path to id
        self._gone = GoneTracks(())

    def run(self) -> ScanResult:
        walk = _walk(self._root, self._clock.rest)
        to_read = self._compare(walk)
        limit = max(JOB_SECONDS, self._clock.elapsed() + READ_SECONDS)
        batch: list[_Read] = []
        complete = True
        try:
            for number, path in enumerate(to_read):
                self._clock.rest()
                # One file at least, so that every job gets further.
                if number and self._clock.elapsed() > limit:
                    complete = False
                    break
                read = _read(self._root, walk.root, path, walk.files[path])
                if read is not None:
                    batch.append(read)
                if len(batch) >= BATCH:
                    self._store(batch)
                    batch = []
            if complete:
                _check_library(self._root, walk.root)
        except LibraryAway:
            self._end_part(batch)
            raise
        if not complete:
            return self._end_part(batch)
        self._store(batch)
        return self._finish()

    def _compare(self, walk: _Walk) -> list[str]:
        """Start or resume the scan, and return the files to read."""
        uncertain = _uncertain(walk)
        with self._db.write() as conn:
            rows = conn.execute(
                "SELECT id, path, size, mtime_ns, missing_since FROM tracks"
            ).fetchall()
            if rows and not walk.files:
                raise LibraryAway("it has no audio files")
            self._id = _unfinished(conn)
            conn.execute("UPDATE scans SET state = 'running' WHERE id = ?", (self._id,))
            conn.execute(
                "DELETE FROM scan_errors WHERE scan_id = ? AND stage = 'walk'", (self._id,)
            )
            self._add_errors(conn, "walk", walk.errors)

            self._tracks = {row["path"]: row["id"] for row in rows}
            self._gone = GoneTracks(
                row["id"]
                for row in rows
                if row["path"] not in walk.files and not uncertain(row["path"])
            )
            current = {
                row["path"]
                for row in rows
                if walk.files.get(row["path"]) == _Stamp(row["size"], row["mtime_ns"])
            }
            returned = [
                row["id"]
                for row in rows
                if row["missing_since"] is not None and row["path"] in current
            ]
            conn.execute(
                "UPDATE tracks SET missing_since = NULL"
                " WHERE id IN (SELECT value FROM json_each(?))",
                (json.dumps(returned),),
            )
            self._count(conn, changed=len(returned))
            for table in ("waiting_files", "damaged_files"):
                current |= _keep_current(conn, table, walk, uncertain)
            tried = conn.execute(
                "SELECT path FROM scan_errors WHERE scan_id = ? AND stage = 'read'", (self._id,)
            )
            current.update(row["path"] for row in tried)
        return [path for path in walk.files if path not in current]

    def _store(self, batch: Sequence[_Read]) -> None:
        if not batch:
            return
        now = int(time.time())
        added = changed = moved = 0
        with self._db.write() as conn:
            for read in batch:
                if read.trouble:
                    self._add_errors(conn, "read", [ScanError(read.path, read.trouble)])
                elif read.path in self._tracks:
                    _update_track(conn, self._tracks[read.path], read)
                    changed += read.tags is not None
                # Empty files all have the same content, which tells nothing.
                elif read.stamp.size and (old := self._gone.with_key(conn, read.key)):
                    self._take_over(conn, old, read)
                    moved += 1
                elif read.tags is None:
                    _insert(conn, "damaged_files", read, message=read.damage)
                elif self._gone.with_tags(conn, read.tags):
                    # A later file may have a better claim to that track.
                    _insert(
                        conn,
                        "waiting_files",
                        read,
                        content_key=read.key,
                        tags=json.dumps(asdict(read.tags)),
                    )
                else:
                    _insert_track(conn, read, now)
                    added += 1
            self._count(conn, added=added, changed=changed, moved=moved)

    def _end_part(self, batch: Sequence[_Read]) -> ScanResult:
        self._store(batch)
        with self._db.write() as conn:
            recompute_compilations(conn)
            return _result(conn, self._id, "partial")

    def _finish(self) -> ScanResult:
        """All files are read. The rest is one transaction, so it happens once or not at all."""
        now = int(time.time())
        with self._db.write() as conn:
            waiting = {
                row["path"]: _Read(
                    row["path"],
                    _Stamp(row["size"], row["mtime_ns"]),
                    row["content_key"],
                    FileTags(**json.loads(row["tags"])),
                )
                for row in conn.execute("SELECT * FROM waiting_files ORDER BY path")
            }
            matches = match_by_tags(
                conn, self._gone, {path: read.tags for path, read in waiting.items() if read.tags}
            )
            for path, read in waiting.items():
                if path in matches:
                    self._take_over(conn, matches[path], read)
                else:
                    _insert_track(conn, read, now)
            conn.execute("DELETE FROM waiting_files")
            self._count(conn, added=len(waiting) - len(matches), moved=len(matches))

            self._mark_missing(conn, now)
            recompute_compilations(conn)
            conn.execute(
                "INSERT OR REPLACE INTO scan_errors (scan_id, path, message, stage)"
                " SELECT ?1, path, read_error, 'note' FROM tracks"
                " WHERE read_error != '' AND missing_since IS NULL"
                " UNION ALL SELECT ?1, path, message, 'note' FROM damaged_files",
                (self._id,),
            )
            conn.execute(
                "UPDATE scans SET state = 'finished', finished_at = ? WHERE id = ?", (now, self._id)
            )
            conn.execute("DELETE FROM scans WHERE id != ?", (self._id,))
            return _result(conn, self._id, "finished")

    def _mark_missing(self, conn: sqlite3.Connection, now: int) -> None:
        lost = [
            row["id"]
            for row in conn.execute("SELECT id FROM tracks WHERE missing_since IS NULL")
            if row["id"] in self._gone.ids
        ]
        (known,) = conn.execute(
            "SELECT count(*) FROM tracks WHERE missing_since IS NULL"
        ).fetchone()
        held_before = conn.execute(
            "SELECT 1 FROM scans WHERE state = 'finished' AND held > 0"
        ).fetchone()
        if len(lost) >= LARGE_LOSS and len(lost) * 2 > known and not held_before:
            conn.execute("UPDATE scans SET held = ? WHERE id = ?", (len(lost), self._id))
            message = (
                f"{len(lost)} of {known} tracks are gone. If the next scan does not find them"
                " either, they will be hidden until they return"
            )
            self._add_errors(conn, "note", [ScanError("", message)])
            return
        conn.execute(
            "UPDATE tracks SET missing_since = ? WHERE id IN (SELECT value FROM json_each(?))",
            (now, json.dumps(lost)),
        )
        self._count(conn, missing=len(lost))

    def _take_over(self, conn: sqlite3.Connection, track_id: int, read: _Read) -> None:
        self._gone.ids.discard(track_id)
        _update_track(conn, track_id, read)

    def _count(
        self,
        conn: sqlite3.Connection,
        added: int = 0,
        changed: int = 0,
        moved: int = 0,
        missing: int = 0,
    ) -> None:
        conn.execute(
            "UPDATE scans SET added = added + ?, changed = changed + ?, moved = moved + ?,"
            " missing = missing + ? WHERE id = ?",
            (added, changed, moved, missing, self._id),
        )

    def _add_errors(
        self, conn: sqlite3.Connection, stage: str, errors: Iterable[ScanError]
    ) -> None:
        conn.executemany(
            "INSERT OR REPLACE INTO scan_errors (scan_id, path, message, stage)"
            " VALUES (?, ?, ?, ?)",
            [(self._id, error.path, error.message, stage) for error in errors],
        )


# --- Rows --------------------------------------------------------------------


def _keep_current(
    conn: sqlite3.Connection, table: str, walk: _Walk, uncertain: Callable[[str], bool]
) -> set[str]:
    """Drop the files that have changed or are gone, and return the paths that are left."""
    rows = conn.execute(f"SELECT path, size, mtime_ns FROM {table}").fetchall()  # noqa: S608
    stale = [
        row["path"]
        for row in rows
        if walk.files.get(row["path"]) != _Stamp(row["size"], row["mtime_ns"])
        and not uncertain(row["path"])
    ]
    conn.execute(
        f"DELETE FROM {table} WHERE path IN (SELECT value FROM json_each(?))",  # noqa: S608
        (json.dumps(stale),),
    )
    return {row["path"] for row in rows} - set(stale)


def _insert(conn: sqlite3.Connection, table: str, read: _Read, **values: object) -> None:
    row = {
        "path": read.path,
        "size": read.stamp.size,
        "mtime_ns": read.stamp.mtime_ns,
        **values,
    }
    marks = ", ".join("?" * len(row))
    conn.execute(
        f"INSERT INTO {table} ({', '.join(row)}) VALUES ({marks})",  # noqa: S608
        list(row.values()),
    )


def _insert_track(conn: sqlite3.Connection, read: _Read, now: int) -> None:
    assert read.tags is not None  # noqa: S101
    _insert(
        conn,
        "tracks",
        read,
        directory=_directory(read.path),
        content_key=read.key,
        added_at=now,
        compilation_effective=bool(read.tags.album and read.tags.compilation_tag),
        **{name: getattr(read.tags, name) for name in _TAG_COLUMNS},
    )


def _update_track(conn: sqlite3.Connection, track_id: int, read: _Read) -> None:
    """The file of a track changed or moved. A damaged file leaves the tags as they were."""
    row: dict[str, object] = {
        "path": read.path,
        "directory": _directory(read.path),
        "size": read.stamp.size,
        "mtime_ns": read.stamp.mtime_ns,
        "content_key": read.key,
        "missing_since": None,
        "read_error": read.damage,
    }
    if read.tags is not None:
        row |= {name: getattr(read.tags, name) for name in _TAG_COLUMNS}
    conn.execute(
        f"UPDATE tracks SET {', '.join(f'{name} = ?' for name in row)} WHERE id = ?",  # noqa: S608
        [*row.values(), track_id],
    )
