"""Locks that hold between processes, for the web server and the job worker.

They are flock() locks on files under /data, the one place that both can write.

- The kernel ties the lock to the open file and drops it when the last descriptor
  closes, however the process ended. So SIGKILL never leaves one behind, and what is
  in the file, or that it exists, means nothing.
- Each use opens the file anew, so the lock also holds between threads. A POSIX lock,
  as lockf() takes, would not, and is lost when any descriptor of the file closes.
- Both processes run on one machine, usually in one container, and see one file
  system. There flock() works on local disks, bind mounts, and Docker volumes. Linux
  turns it into a byte range lock on NFS, which needs the file open for writing, as it
  is here. SQLite needs working locks in the same folder anyway.

A lock file is never deleted: another process might hold a lock on the old one.
"""

import fcntl
import os
import time
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path

_FIRST_PAUSE = 0.001
_LONGEST_PAUSE = 0.02


class Busy(TimeoutError):
    """The lock was not free in time."""


@contextmanager
def _locked(path: Path, deadline: float) -> Iterator[None]:
    # Not inherited by programs that are started meanwhile.
    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
    try:
        pause = _FIRST_PAUSE
        while True:  # flock() has no timeout of its own
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                left = deadline - time.monotonic()
                if left <= 0:
                    raise Busy(f"{path.name} is busy") from None
            time.sleep(min(pause, left))
            pause = min(pause * 2, _LONGEST_PAUSE)
        try:
            yield
        finally:
            # Not left to close(): a thread may be starting a program right now, whose
            # process has a copy of the descriptor for a moment.
            fcntl.flock(fd, fcntl.LOCK_UN)
    finally:
        os.close(fd)


@contextmanager
def exclusive(path: Path, timeout: float) -> Iterator[None]:
    """Hold the lock at `path` alone. Raises Busy after `timeout` seconds.

    Not reentrant. Whoever waits holds a second lock, as the next in line, so a process
    that takes the lock again and again cannot keep the other from it.
    """
    deadline = time.monotonic() + timeout
    path.parent.mkdir(parents=True, exist_ok=True)
    with ExitStack() as held:
        with _locked(path.with_name(path.name + ".next"), deadline):
            held.enter_context(_locked(path, deadline))
        yield
