"""What the server needs of library scans: when they run, and how they went.

The scan itself runs in the worker process, in fig/library/scanner.py. The two share
nothing but the database.
"""

import logging
import sqlite3
import threading
import time
from dataclasses import dataclass
from typing import Literal

from fig.db import Database
from fig.jobs.queue import JobQueue

log = logging.getLogger(__name__)

KIND = "scan"
KEY = ""  # there is one scan job at most, so two scans never run at once
# Ahead of backfills, and behind what a listener waits for.
PRIORITY = 10
_MOST_ERRORS = 500


@dataclass(frozen=True, slots=True)
class ScanError:
    path: str
    message: str


@dataclass(frozen=True, slots=True)
class LastScan:
    finished_at: int
    added: int
    changed: int
    moved: int
    missing: int
    errors: list[ScanError]


@dataclass(frozen=True, slots=True)
class LibraryStatus:
    state: Literal["idle", "scanning", "unavailable"]
    track_count: int
    last_scan: LastScan | None


def library_status(db: Database, jobs: JobQueue) -> LibraryStatus:
    # The job first. The other way round, a scan that ends in between would look idle
    # with the results of the scan before it.
    job = jobs.get(KIND, KEY)
    # The job tells, because it is put right when a worker dies. A job that waits after a
    # failure, possibly for an hour, is not scanning.
    scanning = job is not None and (
        job.state == "running" or (job.state == "queued" and job.run_at <= time.time())
    )
    with db.read() as conn:
        (track_count,) = conn.execute(
            "SELECT count(*) FROM tracks WHERE missing_since IS NULL"
        ).fetchone()
        away = conn.execute("SELECT 1 FROM scans WHERE state = 'unavailable'").fetchone()
        last_scan = _last_scan(conn)
    state: Literal["idle", "scanning", "unavailable"] = (
        "scanning" if scanning else "unavailable" if away else "idle"
    )
    return LibraryStatus(state, track_count, last_scan)


def _last_scan(conn: sqlite3.Connection) -> LastScan | None:
    row = conn.execute(
        "SELECT * FROM scans WHERE state = 'finished' ORDER BY id DESC LIMIT 1"
    ).fetchone()
    if row is None:
        return None
    errors = [
        ScanError(error["path"], error["message"])
        for error in conn.execute(
            "SELECT path, message FROM scan_errors WHERE scan_id = ? ORDER BY path LIMIT ?",
            (row["id"], _MOST_ERRORS),
        )
    ]
    if len(errors) == _MOST_ERRORS:
        (total,) = conn.execute(
            "SELECT count(*) FROM scan_errors WHERE scan_id = ?", (row["id"],)
        ).fetchone()
        if total > _MOST_ERRORS:
            errors.append(ScanError("", f"{total - _MOST_ERRORS} more problems are not listed"))
    return LastScan(
        finished_at=row["finished_at"],
        added=row["added"],
        changed=row["changed"],
        moved=row["moved"],
        missing=row["missing"],
        errors=errors,
    )


def request_scan(jobs: JobQueue) -> None:
    """Scan now, or once more after the scan that is running."""
    jobs.hurry(KIND, KEY)
    jobs.add(KIND, KEY, PRIORITY)


class ScanTimer:
    """Asks for a scan when it starts, and then at every interval."""

    def __init__(self, jobs: JobQueue, minutes: float) -> None:
        self._jobs = jobs
        self._seconds = minutes * 60
        self._stopping = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._stopping.clear()
        self._thread = threading.Thread(target=self._run, name="fig-scan-timer", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        """Does nothing if it was not started."""
        self._stopping.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None

    def _run(self) -> None:
        while not self._stopping.is_set():
            try:
                job = self._jobs.get(KIND, KEY)
                # A running job would run once more, which a slow first scan does not need.
                if job is None or job.state != "running":
                    self._jobs.add(KIND, KEY, PRIORITY)
            except (OSError, sqlite3.Error):
                log.exception("a library scan could not be added")
            self._stopping.wait(self._seconds)
