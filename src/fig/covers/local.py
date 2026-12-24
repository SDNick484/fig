"""Find a track's cover: the one chosen for its album, or else in its file or its folder.

A chosen cover is only looked up: see fig/covers/chosen.py. The rest is about the others.

A cover is looked for when it is first asked for. The answer, also "none", is
kept with what it was based on: the file as the scanner last saw it, and the
names, sizes, and mtimes of the folder's images. Asking again costs a stat of
the track and, unless the cover is embedded, a listing of its folder. No file is
read until one of those changes. When the library cannot be looked at, what is
stored stays as it is.
"""

import hashlib
import logging
import re
import sqlite3
import stat
import threading
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from fig.context_music import _GROUP_ARTIST
from fig.covers.store import MOST_BYTES, BadImage, CoverStore
from fig.library.tags import UnreadableFile, read_embedded_cover
from fig.locks import Busy

log = logging.getLogger(__name__)

IMAGE_EXTENSIONS = frozenset({".jpg", ".jpeg", ".png", ".webp", ".gif"})
# A folder image whose name holds an earlier word wins.
NAMES = ("front", "cover", "folder", "album")
_DISC_FOLDER = re.compile(r"(?:cd|dis[ck]|dvd)[ ._-]*[0-9]{1,2}(?:\s*[-(\[].*)?", re.IGNORECASE)
LOCAL_SOURCES = ("embedded", "folder")

# One reader for each folder, so that its tracks asked for together read its image once.
_folder_locks = tuple(threading.Lock() for _ in range(32))


class _Unavailable(Exception):
    """The library could not be looked at, so nothing may be concluded from it."""


@dataclass(frozen=True)
class _Folder:
    directory: str  # relative to the library root
    images: tuple[Path, ...]  # best first
    basis: str


def _rank(name: str, size: int) -> tuple[int, bool, int, str]:
    """ "cover" before "back cover", and then the larger file."""
    stem = PurePosixPath(name).stem.lower()
    place = next((i for i, word in enumerate(NAMES) if word in stem), len(NAMES))
    return place, stem not in NAMES, -size, name


def _images(root: Path, directory: str) -> list[tuple[str, int, int]]:
    """(name, size, mtime) of each usable image in a folder inside the library."""
    folder = (root / directory).resolve()
    if not folder.is_relative_to(root):
        return []
    found = []
    for path in folder.iterdir():
        if path.name.startswith(".") or path.suffix.lower() not in IMAGE_EXTENSIONS:
            continue
        try:
            if not path.resolve().is_relative_to(root):
                continue
            status = path.stat()
        except (FileNotFoundError, RuntimeError):  # a dangling link, or a loop of them
            continue
        if stat.S_ISREG(status.st_mode) and status.st_size <= MOST_BYTES:
            found.append((path.name, status.st_size, status.st_mtime_ns))
    return found


def _folder(root: Path, path: str) -> _Folder:
    """The images for the track at `path`: its folder's, or a disc folder's parent's."""
    own = PurePosixPath(path).parent
    directory = own
    try:
        found = _images(root, str(directory))
        if not found and _DISC_FOLDER.fullmatch(own.name):
            directory = own.parent
            found = _images(root, str(directory))
    except (OSError, RuntimeError) as error:
        raise _Unavailable from error
    name = "" if str(directory) == "." else str(directory)
    found.sort(key=lambda image: _rank(image[0], image[1]))
    # A digest: a name need not be valid UTF-8, which SQLite would refuse.
    listing = repr((name, sorted(found))).encode("utf-8", "surrogateescape")
    images = tuple(root / name / image[0] for image in found)
    return _Folder(name, images, hashlib.sha256(listing).hexdigest())


def _read_image(path: Path) -> bytes:
    with path.open("rb") as file:
        return file.read(MOST_BYTES + 1)


def _folder_cover(conn: sqlite3.Connection, store: CoverStore, folder: _Folder) -> str | None:
    if not folder.images:
        return None
    with _folder_locks[hash(folder.directory) % len(_folder_locks)]:
        rows = conn.execute(
            "SELECT basis, hash FROM cover_folders WHERE directory = ?", (folder.directory,)
        ).fetchall()
        if rows and rows[0]["basis"] == folder.basis:
            known: str | None = rows[0]["hash"]
            if known is None or store.has(known):
                return known
        found, failed = None, False
        for image in folder.images:
            try:
                found = store.put(_read_image(image))
                break
            except BadImage as error:
                log.warning("unusable folder image in %r: %s", folder.directory, error)
            except Busy as error:  # and so would the next image be
                raise _Unavailable from error
            except FileNotFoundError:
                failed = True
            except OSError:
                log.warning("cannot read an image in %r", folder.directory, exc_info=True)
                failed = True
        if failed:  # a better image may be there next time
            if found is None:
                raise _Unavailable
            return found
        conn.execute(
            "INSERT INTO cover_folders (directory, basis, hash) VALUES (?, ?, ?)"
            " ON CONFLICT (directory) DO UPDATE SET basis = excluded.basis, hash = excluded.hash",
            (folder.directory, folder.basis, found),
        )
        return found


def _embedded_cover(store: CoverStore, root: Path, path: str) -> str | None:
    try:
        file = (root / path).resolve()
        if not file.is_relative_to(root):
            return None
        data = read_embedded_cover(file)
    except UnreadableFile as error:
        if isinstance(error.__cause__, OSError):
            raise _Unavailable from error
        return None
    except (OSError, RuntimeError) as error:
        raise _Unavailable from error
    if data is None:
        return None
    try:
        return store.put(data)
    except BadImage as error:
        log.warning("unusable embedded cover: %s", error)
        return None
    except Busy as error:
        raise _Unavailable from error


def _record(
    conn: sqlite3.Connection,
    track_id: int,
    hash: str | None,
    source: str,
    track_basis: str,
    folder_basis: str,
) -> str | None:
    """Store what was found locally, and return the track's cover.

    Finding nothing keeps a fetched cover, also one that was set while we looked.
    """
    keep = (
        "excluded.hash IS NULL AND covers.hash IS NOT NULL"
        " AND covers.source NOT IN ('embedded', 'folder')"
    )
    rows = conn.execute(
        "INSERT INTO covers (track_id, hash, source, track_basis, folder_basis)"  # noqa: S608
        " VALUES (?, ?, ?, ?, ?) ON CONFLICT (track_id) DO UPDATE SET"
        f" hash = CASE WHEN {keep} THEN covers.hash ELSE excluded.hash END,"
        f" source = CASE WHEN {keep} THEN covers.source ELSE excluded.source END,"
        " track_basis = excluded.track_basis, folder_basis = excluded.folder_basis"
        " RETURNING hash",
        (track_id, hash, source, track_basis, folder_basis),
    ).fetchall()
    result: str | None = rows[0]["hash"]
    return result


def set_cover(conn: sqlite3.Connection, track_id: int, hash: str, source: str) -> None:
    """Give a track a cover that is in the store.

    `source` is "embedded", "folder", or a provider's name. A fetched cover never
    replaces one from the library.
    """
    guard = "" if source in LOCAL_SOURCES else " WHERE covers.source NOT IN ('embedded', 'folder')"
    conn.execute(
        "INSERT INTO covers (track_id, hash, source) VALUES (?, ?, ?)"  # noqa: S608
        " ON CONFLICT (track_id) DO UPDATE SET hash = excluded.hash, source = excluded.source"
        + guard,
        (track_id, hash, source),
    )


def track_basis(track: sqlite3.Row) -> str:
    """What a cover that was found in a file, or not, is based on."""
    return (
        f"{track['content_key']}:{track['size']}:{track['mtime_ns']}:{track['has_embedded_cover']}"
    )


def _chosen_cover(
    conn: sqlite3.Connection, store: CoverStore, track_id: int, track: sqlite3.Row
) -> str | None:
    """The latest choice that any song of the album carries, also one whose file is missing."""
    if track["album"]:
        # CROSS JOIN starts at the album, which has an index.
        rows = conn.execute(
            "SELECT c.hash FROM tracks CROSS JOIN chosen_covers c ON c.track_id = id"  # noqa: S608
            f" WHERE album = ? AND {_GROUP_ARTIST} = ? ORDER BY c.choice DESC LIMIT 1",
            (track["album"], track["group_artist"]),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT hash FROM chosen_covers WHERE track_id = ?", (track_id,)
        ).fetchall()
    if not rows:
        return None
    hash: str = rows[0]["hash"]
    if not store.restore(hash):
        log.warning("the chosen cover %s and its original are gone", hash)
        return None
    return hash


def cover_for(conn: sqlite3.Connection, store: CoverStore, track_id: int) -> str | None:
    """The hash of the track's cover, looking for one if anything has changed.

    `conn` should be in autocommit mode, as from Database.connect(): files are
    read between the statements, and a transaction would hold the lock over that.
    """
    tracks = conn.execute(
        "SELECT path, content_key, size, mtime_ns, has_embedded_cover, missing_since,"  # noqa: S608
        f" album, {_GROUP_ARTIST} AS group_artist FROM tracks WHERE id = ?",
        (track_id,),
    ).fetchall()
    if not tracks:
        return None
    track = tracks[0]
    chosen = _chosen_cover(conn, store, track_id, track)
    if chosen is not None:
        return chosen
    rows = conn.execute(
        "SELECT hash, source, track_basis, folder_basis FROM covers WHERE track_id = ?",
        (track_id,),
    ).fetchall()
    row = rows[0] if rows else None
    if row is not None and row["hash"] is not None and not store.has(row["hash"]):
        conn.execute("DELETE FROM covers WHERE track_id = ?", (track_id,))  # its files are gone
        row = None
    stored: str | None = None if row is None else row["hash"]
    if track["missing_since"] is not None:
        return stored

    try:
        root = store.music_dir.resolve()
        (root / track["path"]).stat()
    except (OSError, RuntimeError):
        return stored
    basis = track_basis(track)
    same_file = row is not None and row["track_basis"] == basis
    if same_file and row is not None and row["source"] == "embedded":
        return stored

    remember = True
    # For an unchanged file, any other source means that it holds no usable cover.
    if not same_file and track["has_embedded_cover"]:
        try:
            found = _embedded_cover(store, root, track["path"])
        except _Unavailable:
            if stored is not None:
                return stored
            found, remember = None, False
        if found is not None:
            return _record(conn, track_id, found, "embedded", basis, "")

    try:
        folder = _folder(root, track["path"])
        if same_file and row is not None and row["folder_basis"] == folder.basis:
            return stored
        found = _folder_cover(conn, store, folder)
    except _Unavailable:
        return stored
    if not remember:
        return found if found is not None else stored
    return _record(conn, track_id, found, "folder" if found else "", basis, folder.basis)
