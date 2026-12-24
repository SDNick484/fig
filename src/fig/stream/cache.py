"""Converted files on disk, up to a size limit. The least recently used go first."""

import logging
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from fig.stream.files import OpenFile

log = logging.getLogger(__name__)

# A listener may still be playing a file that was served this recently.
KEEP_SECONDS = 10 * 60.0

_NAME = re.compile(r"[0-9]+-[0-9]+--?[0-9]+\.m4a")
_PART = ".part"


@dataclass(frozen=True, slots=True)
class Key:
    """A changed file has another size or time, and so another key."""

    track_id: int
    size: int
    mtime_ns: int

    @property
    def name(self) -> str:
        return f"{self.track_id}-{self.size}-{self.mtime_ns}.m4a"


@dataclass(slots=True)
class _Entry:
    size: int
    used: float  # by the cache's clock
    readers: int = 0


class TranscodeCache:
    """Safe to use from any thread, but only from one process.

    The time of last use is kept as the file's access time, so it survives a restart.
    """

    def __init__(self, folder: Path, limit: int, clock: Callable[[], float] = time.time) -> None:
        self._folder = folder
        self._limit = limit
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: dict[str, _Entry] = {}
        folder.mkdir(parents=True, exist_ok=True)
        with os.scandir(folder) as files:
            for file in files:
                if file.name.endswith(_PART):  # from a transcode that was cut off
                    os.unlink(file.path)
                elif _NAME.fullmatch(file.name) and file.is_file(follow_symlinks=False):
                    status = file.stat(follow_symlinks=False)
                    # Not in the future, or a clock that was wrong would keep it for ever.
                    used = min(status.st_atime, clock())
                    self._entries[file.name] = _Entry(status.st_size, used)
        with self._lock:
            self._drop_old()

    def part(self, key: Key) -> Path:
        """Where to write a new file before add()."""
        self._folder.mkdir(parents=True, exist_ok=True)
        return self._folder / (key.name + _PART)

    def add(self, key: Key, part: Path) -> None:
        """Move a complete file into the cache."""
        size = part.stat().st_size
        with self._lock:
            part.replace(self._folder / key.name)
            entry = self._entries.setdefault(key.name, _Entry(size, self._clock()))
            entry.size = size
            self._mark_used(key.name, entry)
            self._drop_old()

    def find(self, key: Key) -> int | None:
        """The size if it is there. This counts as a use, because a request for it follows."""
        file = self.open(key)
        if file is None:
            return None
        with file:
            return file.size

    def open(self, key: Key) -> OpenFile | None:
        """The file stays in the cache at least until it is closed, and for a while after."""
        path = self._folder / key.name
        with self._lock:
            entry = self._entries.get(key.name)
            if entry is None:
                return None
            try:
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            except FileNotFoundError:  # somebody emptied the folder
                del self._entries[key.name]
                return None
            entry.readers += 1
            self._mark_used(key.name, entry)
        return OpenFile(fd, path, lambda: self._release(key.name, entry))

    def _release(self, name: str, entry: _Entry) -> None:
        with self._lock:
            entry.readers -= 1
            self._mark_used(name, entry)
            self._drop_old()

    def _mark_used(self, name: str, entry: _Entry) -> None:
        entry.used = self._clock()
        path = self._folder / name
        try:
            # The modification time is part of what browsers compare, so it stays.
            os.utime(path, ns=(int(entry.used * 1e9), path.stat().st_mtime_ns))
        except FileNotFoundError:
            pass  # somebody emptied the folder. The next open() finds out.
        except OSError as error:
            log.warning("the last use of a converted file was not saved: %s", error.strerror)

    def _drop_old(self) -> None:
        """Go over the limit rather than drop a file that somebody may be playing."""
        total = sum(entry.size for entry in self._entries.values())
        now = self._clock()
        for name, entry in sorted(self._entries.items(), key=lambda item: item[1].used):
            if total <= self._limit:
                return
            if entry.readers or now - entry.used < KEEP_SECONDS:
                continue
            try:
                (self._folder / name).unlink(missing_ok=True)
            except OSError as error:
                log.warning("a converted file could not be removed: %s", error.strerror)
                continue
            del self._entries[name]
            total -= entry.size
