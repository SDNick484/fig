"""Open files of the library, and never anything outside it."""

import errno
import os
import stat
from collections.abc import Callable
from pathlib import Path
from typing import Self


class FileMissing(Exception):
    """There is no such file in the library, or it cannot be opened. Asking again is no use."""


class LibraryUnavailable(Exception):
    """The disk or the share failed, which says nothing about the file."""


class OpenFile:
    """An open file with its size and time. Reading it does not depend on its name any more."""

    def __init__(self, fd: int, path: Path, on_close: Callable[[], None] | None = None) -> None:
        self._file = os.fdopen(fd, "rb", buffering=0)
        self._on_close = on_close
        self.path = path
        status = os.fstat(fd)
        self.size = status.st_size
        self.mtime_ns = status.st_mtime_ns

    def read(self, length: int, offset: int) -> bytes:
        """Up to `length` bytes, and none only at the end of the file."""
        return os.pread(self._file.fileno(), length, offset)

    def close(self) -> None:
        self._file.close()
        on_close, self._on_close = self._on_close, None
        if on_close is not None:
            on_close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()


def open_in_library(root: Path, relative: str) -> OpenFile:
    """Open `relative`, which may go through links as long as it ends up inside `root`.

    Raises FileMissing or LibraryUnavailable.
    """
    try:
        top = Path(os.path.realpath(root, strict=True))
    except OSError as error:
        raise LibraryUnavailable from error
    try:
        real = Path(os.path.realpath(top / relative, strict=True))
        if real == top or not real.is_relative_to(top):
            raise FileMissing
        fd = _open_without_links(top, real.relative_to(top).parts)
    except (FileNotFoundError, NotADirectoryError, PermissionError, ValueError) as error:
        raise FileMissing from error  # ValueError: a null byte
    except OSError as error:
        if error.errno in (errno.ELOOP, errno.ENAMETOOLONG):
            raise FileMissing from error
        raise LibraryUnavailable from error
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise FileMissing
    return OpenFile(fd, real)


def _open_without_links(top: Path, parts: tuple[str, ...]) -> int:
    """Walk down a resolved path. A link that was put there since it was resolved is an error."""
    folder = os.open(top, os.O_RDONLY | os.O_DIRECTORY)
    try:
        for name in parts[:-1]:
            below = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=folder)
            os.close(folder)
            folder = below
        # O_NONBLOCK: opening a named pipe would otherwise wait for a writer.
        return os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=folder)
    finally:
        os.close(folder)
