import sqlite3
import time

import pytest

from fig.db import Database
from fig.jobs.queue import Job, JobQueue


@pytest.fixture
def queue(db: Database) -> JobQueue:
    return JobQueue(db)


def claim(queue: JobQueue) -> Job:
    """Claim the next job, even one that waits for a retry."""
    with queue.db.write() as conn:
        conn.execute("UPDATE jobs SET run_at = 0")
    job = queue.claim()
    assert job is not None
    return job


def drain(queue: JobQueue) -> list[str]:
    keys = []
    while job := queue.claim():
        keys.append(job.key)
        queue.finish(job)
    return keys


def test_highest_priority_first_then_oldest(queue: JobQueue) -> None:
    for key, priority in [("a", 0), ("b", 50), ("c", 0), ("d", 100), ("e", 50)]:
        queue.add("mood", key, priority)
    assert drain(queue) == ["d", "b", "e", "a", "c"]


def test_adding_twice_keeps_one_job_with_the_higher_priority(queue: JobQueue) -> None:
    queue.add("mood", "a", 5)
    queue.add("mood", "b", 7)
    queue.add("mood", "a", 10)
    queue.add("mood", "a", 1)
    queue.add("cover", "a", 0)  # another kind is another job
    job = queue.get("mood", "a")
    assert job is not None
    assert job.priority == 10
    assert drain(queue) == ["a", "b", "a"]
    assert queue.get("mood", "a") is None


def test_adding_again_keeps_the_place_in_line(queue: JobQueue) -> None:
    for key in ["a", "b", "a"]:
        queue.add("mood", key)
    assert drain(queue) == ["a", "b"]


def test_adding_a_running_job_runs_it_once_more(queue: JobQueue) -> None:
    queue.add("scan", "all")
    first = queue.claim()
    assert first is not None
    queue.add("scan", "all")
    queue.add("scan", "all", 3)
    queue.add("mood", "a", 3)
    assert queue.get("scan", "all") is not None
    with queue.db.read() as conn:
        assert conn.execute("SELECT count(*) FROM jobs WHERE state = 'running'").fetchone()[0] == 1
    queue.finish(first)
    assert drain(queue) == ["a", "all"]  # at the back, and once


def test_retry_delays_then_failed(queue: JobQueue) -> None:
    queue.add("mood", "a", 4)
    for delay in [60, 600, 3600]:
        job = claim(queue)
        before = time.time()
        queue.fail(job.id, job.run, "broken")
        waiting = queue.get("mood", "a")
        assert waiting is not None
        assert (waiting.state, waiting.error, waiting.priority) == ("queued", "broken", 4)
        assert before + delay <= waiting.run_at <= time.time() + delay
        assert queue.claim() is None
        due = queue.seconds_until_due()
        assert due is not None
        assert 0 < due <= delay
    job = claim(queue)
    queue.fail(job.id, job.run, "broken for good")
    failed = queue.get("mood", "a")
    assert failed is not None
    assert (failed.state, failed.attempts, failed.error) == ("failed", 4, "broken for good")
    assert queue.claim() is None
    assert queue.seconds_until_due() is None


def test_adding_a_failed_job_starts_it_afresh(db: Database) -> None:
    queue = JobQueue(db, retry_delays=())
    queue.add("mood", "a", 9)
    job = claim(queue)
    queue.fail(job.id, job.run, "broken")
    queue.add("mood", "b")
    queue.add("mood", "a")
    fresh = queue.get("mood", "a")
    assert fresh is not None
    assert (fresh.state, fresh.attempts, fresh.error, fresh.priority) == ("queued", 0, None, 0)
    assert drain(queue) == ["b", "a"]


def test_adding_a_job_that_waits_for_a_retry_does_not_hurry_it(queue: JobQueue) -> None:
    """A page that asks every few seconds must not use up the tries."""
    queue.add("mood", "a")
    job = claim(queue)
    queue.fail(job.id, job.run, "broken")
    queue.add("mood", "a", 100)
    waiting = queue.get("mood", "a")
    assert waiting is not None
    assert (waiting.attempts, waiting.priority) == (1, 100)
    assert queue.claim() is None


def test_a_last_failure_does_not_lose_a_job_added_meanwhile(db: Database) -> None:
    queue = JobQueue(db, retry_delays=())
    queue.add("scan", "all")
    job = claim(queue)
    queue.add("scan", "all")
    queue.fail(job.id, job.run, "broken")
    assert drain(queue) == ["all"]


def test_postponing_does_not_count(queue: JobQueue) -> None:
    queue.add("cover", "a")
    for _ in range(6):
        job = claim(queue)
        queue.postpone(job, 30)
        assert queue.claim() is None
    waiting = queue.get("cover", "a")
    assert waiting is not None
    assert (waiting.state, waiting.attempts) == ("queued", 0)


def test_released_jobs_are_not_counted(queue: JobQueue) -> None:
    queue.add("scan", "all")
    for _ in range(6):
        assert queue.claim() is not None
        queue.release()
    job = queue.get("scan", "all")
    assert job is not None
    assert (job.state, job.attempts) == ("queued", 0)


def test_a_job_that_always_kills_its_worker_is_given_up(queue: JobQueue) -> None:
    queue.add("mood", "a")
    assert queue.claim() is not None
    queue.recover()
    assert queue.claim() is not None  # at once the first time
    queue.recover()
    assert queue.claim() is None  # and like any failure after that
    for _ in range(2):
        claim(queue)
        queue.recover()
    job = queue.get("mood", "a")
    assert job is not None
    assert job.state == "failed"
    assert job.error is not None
    assert "died" in job.error


def test_a_result_from_an_earlier_run_is_ignored(queue: JobQueue) -> None:
    queue.add("mood", "a")
    old = queue.claim()
    queue.recover()
    new = queue.claim()
    assert old is not None
    assert new is not None
    queue.finish(old)
    queue.fail(old.id, old.run, "late")
    queue.postpone(old, 5)
    job = queue.get("mood", "a")
    assert job is not None
    assert (job.state, job.run) == ("running", new.run)


def test_an_error_with_a_file_name_that_is_not_utf8(queue: JobQueue) -> None:
    queue.add("mood", "a")
    job = claim(queue)
    queue.fail(job.id, job.run, "cannot open bad\udcffname " + "x" * 10_000)
    stored = queue.get("mood", "a")
    assert stored is not None
    assert stored.error is not None
    assert stored.error.startswith("cannot open bad\\udcffname")
    assert len(stored.error) <= 2000


def test_a_clock_set_back_does_not_delay_new_jobs(
    queue: JobQueue, monkeypatch: pytest.MonkeyPatch
) -> None:
    queue.add("mood", "a")
    monkeypatch.setattr(time, "time", lambda: 1000.0)
    assert queue.seconds_until_due() == 0
    assert drain(queue) == ["a"]


def test_no_transaction_is_left_open(queue: JobQueue) -> None:
    queue.add("mood", "a")
    job = queue.claim()
    assert job is not None
    conn = sqlite3.connect(queue.db.path, timeout=0, isolation_level=None)
    conn.execute("BEGIN IMMEDIATE")
    conn.execute("ROLLBACK")
    conn.close()


def test_add_tells_the_listener(queue: JobQueue) -> None:
    seen: list[Job | None] = []
    queue.on_add = lambda: seen.append(queue.get("mood", "a"))
    queue.add("mood", "a")
    assert seen[0] is not None  # after the commit


def test_a_job_that_waits_after_a_failure_can_be_hurried(queue: JobQueue) -> None:
    queue.add("scan", "a")
    queue.add("scan", "b")
    for job in (queue.claim(), queue.claim()):
        assert job is not None
        queue.fail(job.id, job.run, "broken")
    assert queue.claim() is None
    queue.hurry("scan", "b")
    job = queue.claim()
    assert job is not None
    assert (job.key, job.attempts) == ("b", 1)
    queue.hurry("scan", "b")  # running, and left alone
    assert queue.get("scan", "b") == job
