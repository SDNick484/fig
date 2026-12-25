"""The queue of background jobs, kept in the database.

The web process adds jobs, and so may a handler in the worker process. Every
method is one short write transaction of its own, so none of them may be called
inside a Database.write() block.
"""

import sqlite3
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

from fig.db import Database

RETRY_DELAYS = (60.0, 600.0, 3600.0)
_MAX_ERROR = 2000


@dataclass(frozen=True, slots=True)
class Job:
    id: int
    kind: str
    key: str
    priority: int
    state: Literal["queued", "running", "failed"]
    run_at: float
    attempts: int
    run: int
    again: bool
    error: str | None


def _job(row: sqlite3.Row) -> Job:
    return Job(**{**dict(row), "again": bool(row["again"])})


def _storable(text: str) -> str:
    """SQLite refuses the lone surrogates of a file name that is not valid UTF-8."""
    return text.encode("utf-8", "backslashreplace").decode("utf-8")[:_MAX_ERROR]


class JobQueue:
    def __init__(self, db: Database, retry_delays: Sequence[float] = RETRY_DELAYS) -> None:
        self.db = db
        self.retry_delays = tuple(retry_delays)
        # Called after each add. The worker sets it, so that a job starts at once.
        self.on_add: Callable[[], None] = lambda: None

    def add(self, kind: str, key: str, priority: int = 0) -> None:
        """Ask for a job. A kind and key is in the queue at most once.

        - Waiting already: it keeps its place, its retry delay, and the higher priority.
        - Running now: it runs once more afterwards, because what it has read may be old.
        - Failed for good: it starts afresh.
        """
        with self.db.write() as conn:
            conn.execute(
                "DELETE FROM jobs WHERE kind = ? AND key = ? AND state = 'failed'", (kind, key)
            )
            conn.execute(
                "INSERT INTO jobs (kind, key, priority) VALUES (?, ?, ?)"
                " ON CONFLICT (kind, key) DO UPDATE SET"
                " priority = max(priority, excluded.priority), again = (state = 'running')",
                (kind, key, priority),
            )
        self.on_add()

    def add_new(self, kind: str, keys: Iterable[str], priority: int = 0) -> None:
        """Ask for jobs that are not there yet, in one transaction.

        Unlike add(), it leaves one that runs or that failed for good as it is.
        """
        with self.db.write() as conn:
            conn.executemany(
                "INSERT INTO jobs (kind, key, priority) VALUES (?, ?, ?)"
                " ON CONFLICT (kind, key) DO NOTHING",
                [(kind, key, priority) for key in keys],
            )
        self.on_add()

    def hurry(self, kind: str, key: str) -> None:
        """End the retry delay of a job that waits. Call it before add(), which wakes the worker."""
        with self.db.write() as conn:
            conn.execute(
                "UPDATE jobs SET run_at = 0 WHERE kind = ? AND key = ? AND state = 'queued'",
                (kind, key),
            )

    def get(self, kind: str, key: str) -> Job | None:
        """The job as it stands. None means it was never added, or it is done."""
        with self.db.read() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE kind = ? AND key = ?", (kind, key)
            ).fetchone()
        return None if row is None else _job(row)

    # The rest is for the worker.

    def claim(self) -> Job | None:
        """Mark the next due job as running: highest priority first, then oldest."""
        with self.db.write() as conn:
            rows = conn.execute(
                "UPDATE jobs SET state = 'running', run = run + 1, again = 0 WHERE id ="
                " (SELECT id FROM jobs WHERE state = 'queued' AND run_at <= ?"
                " ORDER BY priority DESC, id LIMIT 1) RETURNING *",
                (time.time(),),
            ).fetchall()
        return _job(rows[0]) if rows else None

    def seconds_until_due(self) -> float | None:
        """Time until a waiting job may run, or None when nothing waits."""
        with self.db.read() as conn:
            (due,) = conn.execute("SELECT min(run_at) FROM jobs WHERE state = 'queued'").fetchone()
        return None if due is None else max(0.0, due - time.time())

    def finish(self, job: Job) -> None:
        with self.db.write() as conn:
            row = _running(conn, job.id, job.run)
            if row is not None:
                _remove(conn, row)

    def fail(self, job_id: int, run: int, error: str) -> None:
        """Count a failure. Wait before the next try, or give up after the last one."""
        with self.db.write() as conn:
            row = _running(conn, job_id, run)
            if row is not None:
                self._failed(conn, row, error)

    def postpone(self, job: Job, seconds: float) -> None:
        """Run it again later, without counting a failure."""
        with self.db.write() as conn:
            conn.execute(
                "UPDATE jobs SET state = 'queued', run_at = ?"
                " WHERE id = ? AND run = ? AND state = 'running'",
                (time.time() + max(0.0, seconds), job.id, job.run),
            )

    def release(self) -> None:
        """Put running jobs back, uncounted, after a clean stop. No worker may be running."""
        with self.db.write() as conn:
            conn.execute("UPDATE jobs SET state = 'queued', run_at = 0 WHERE state = 'running'")

    def recover(self) -> None:
        """Put back jobs whose worker died. No worker may be running.

        This counts as a failure, or a job that kills its worker would run for
        ever. The first time is most likely not the job's fault, so that one runs
        again without a delay.
        """
        with self.db.write() as conn:
            for row in conn.execute("SELECT * FROM jobs WHERE state = 'running'").fetchall():
                self._failed(conn, row, "the worker died during the job", first_at_once=True)

    def _failed(
        self, conn: sqlite3.Connection, row: sqlite3.Row, error: str, first_at_once: bool = False
    ) -> None:
        failures = row["attempts"] + 1
        if failures <= len(self.retry_delays):
            at_once = first_at_once and failures == 1
            run_at = 0.0 if at_once else time.time() + self.retry_delays[failures - 1]
            state = "queued"
        elif row["again"]:
            _remove(conn, row)
            return
        else:
            run_at, state = 0.0, "failed"
        conn.execute(
            "UPDATE jobs SET state = ?, run_at = ?, attempts = ?, error = ? WHERE id = ?",
            (state, run_at, failures, _storable(error), row["id"]),
        )


def _running(conn: sqlite3.Connection, job_id: int, run: int) -> sqlite3.Row | None:
    row: sqlite3.Row | None = conn.execute(
        "SELECT * FROM jobs WHERE id = ? AND run = ? AND state = 'running'", (job_id, run)
    ).fetchone()
    return row


def _remove(conn: sqlite3.Connection, row: sqlite3.Row) -> None:
    """End a job. One that was added again while it ran goes to the back, as a new job."""
    conn.execute("DELETE FROM jobs WHERE id = ?", (row["id"],))
    if row["again"]:
        conn.execute(
            "INSERT INTO jobs (kind, key, priority) VALUES (?, ?, ?)",
            (row["kind"], row["key"], row["priority"]),
        )
