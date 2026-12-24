"""The worker, with real child processes.

Nothing here measures speed. Tests wait for a condition with a generous limit, and
where something must not happen, they wait for later work that proves it did not.
"""

import asyncio
import contextlib
import json
import os
import pickle
import signal
import subprocess
import sys
import time
from collections.abc import Callable, Iterator, Sequence
from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.jobs import registry, worker
from fig.jobs.queue import JobQueue
from fig.jobs.worker import JobContext, Worker, foreground
from tests.jobs.handlers import HANDLERS

LIMIT = 60.0

Start = Callable[..., Worker]


def wait_for[T](condition: Callable[[], T], what: str = "the condition") -> T:
    end = time.monotonic() + LIMIT
    while not (value := condition()):
        assert time.monotonic() < end, f"gave up waiting for {what}"
        time.sleep(0.005)
    return value


def alive(pid: int) -> bool:
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
    except (FileNotFoundError, ProcessLookupError):
        return False
    return stat.rpartition(")")[2].split()[0] not in "ZX"


@pytest.fixture
def data(db: Database) -> Path:
    return db.path.parent


@pytest.fixture
def start(db: Database, settings: Settings) -> Iterator[Start]:
    """Start a worker for the queue it is given. Stops it, and checks that nothing is left."""
    started: list[Worker] = []

    def start_worker(queue: JobQueue, **options: float) -> Worker:
        started.append(Worker(queue, settings, HANDLERS, **options))
        started[-1].start()
        return started[-1]

    yield start_worker
    for each in started:
        pid = each.pid
        each.stop()
        assert each.pid is None
        assert pid is None or not alive(pid)


def lines(data: Path, name: str = "log") -> list[str]:
    file = data / name
    return file.read_text().splitlines() if file.exists() else []


def pids(data: Path, count: int) -> list[int]:
    wait_for(lambda: len(lines(data, "pids")) >= 1, "the job to start")
    found = [int(pid) for line in lines(data, "pids") for pid in line.split()]
    assert len(found) == count
    return found


def done(queue: JobQueue, *jobs: tuple[str, str]) -> None:
    for kind, key in jobs:
        wait_for(lambda k=kind, y=key: queue.get(k, y) is None, f"{kind} {key} to be done")


def test_runs_one_at_a_time_in_order(db: Database, data: Path, start: Start) -> None:
    queue = JobQueue(db)
    for key, priority in [("a", 0), ("b", 0), ("c", 5)]:
        queue.add("hold", key, priority)
        (data / f"{key}.go").touch()
    start(queue)
    done(queue, ("hold", "a"), ("hold", "b"), ("hold", "c"))
    assert lines(data) == [f"{key} {what}" for key in "cab" for what in ("started", "ended")]
    assert len(set(lines(data, "pids"))) == 1


def test_a_new_job_wakes_an_idle_worker(db: Database, start: Start) -> None:
    """The child looks by itself only once a minute, which is LIMIT."""
    queue = JobQueue(db)
    start(queue)
    began = time.monotonic()
    for number in range(5):
        queue.add("record", str(number))
        done(queue, ("record", str(number)))
    assert time.monotonic() - began < worker._LONGEST_IDLE


def test_low_priority_and_few_imports(
    db: Database, settings: Settings, data: Path, start: Start
) -> None:
    queue = JobQueue(db)
    queue.add("describe", "")
    start(queue)
    done(queue, ("describe", ""))
    about = json.loads(lines(data, "about")[0])
    assert about["nice"] == 19
    assert about["io_class"] in (3, None)
    assert about["music_dir"] == str(settings.music_dir)
    assert not {"fastapi", "starlette", "numpy", "pytest", "PIL", "httpx"} & set(about["modules"])
    # A program that a handler starts gets 0, 1, and 2, and the one ls opens itself.
    assert len(about["program_files"]) == 4


def test_a_handler_can_add_jobs(db: Database, data: Path, start: Start) -> None:
    queue = JobQueue(db)
    queue.add("add_more", "x")
    start(queue)
    wait_for(lambda: lines(data) == ["x from a handler"])


def test_failures_are_retried_then_kept_with_the_error(
    db: Database, data: Path, start: Start
) -> None:
    queue = JobQueue(db, retry_delays=(0.001, 0.002, 0.003))
    queue.add("fail", "a")
    start(queue)
    wait_for(lambda: (job := queue.get("fail", "a")) and job.state == "failed")
    assert lines(data) == ["a"] * 4
    job = queue.get("fail", "a")
    assert job is not None
    assert job.error == "ValueError: cannot read bad\\udcffname"


@pytest.mark.parametrize("kind", ["broken", "unheard_of"])
def test_a_kind_that_cannot_run_does_not_stop_the_others(
    db: Database, start: Start, kind: str
) -> None:
    queue = JobQueue(db, retry_delays=())
    queue.add(kind, "a", 10)
    queue.add("record", "b")
    start(queue)
    done(queue, ("record", "b"))
    job = queue.get(kind, "a")
    assert job is not None
    assert job.state == "failed"


def test_retry_later_is_not_a_failure(db: Database, data: Path, start: Start) -> None:
    queue = JobQueue(db, retry_delays=())
    queue.add("later", "7")
    start(queue)
    done(queue, ("later", "7"))
    assert lines(data) == ["7"] * 8


def test_a_job_over_the_limit_is_stopped_and_counted(
    db: Database, data: Path, start: Start
) -> None:
    queue = JobQueue(db, retry_delays=())
    queue.add("stubborn", "a", 1)
    queue.add("record", "b")
    start(queue, job_limit=5.0)
    processes = pids(data, 2)
    wait_for(lambda: (job := queue.get("stubborn", "a")) and job.state == "failed")
    job = queue.get("stubborn", "a")
    assert job is not None
    assert job.error == "stopped after running for 5 seconds"
    wait_for(lambda: not any(alive(pid) for pid in processes), "both processes to end")
    done(queue, ("record", "b"))


def test_a_killed_worker_is_replaced_and_its_job_runs_again(
    db: Database, data: Path, start: Start
) -> None:
    queue = JobQueue(db)
    queue.add("hold", "a")
    running = start(queue)
    (child,) = pids(data, 1)
    assert child == running.pid
    os.kill(child, signal.SIGKILL)
    wait_for(lambda: len(lines(data, "pids")) == 2, "the job to run again")
    assert not alive(child)
    (data / "a.go").touch()
    done(queue, ("hold", "a"))
    assert lines(data) == ["a started", "a started", "a ended"]


def test_what_a_killed_worker_left_running_is_stopped(
    db: Database, data: Path, start: Start
) -> None:
    queue = JobQueue(db, retry_delays=())
    queue.add("stubborn", "a")
    start(queue)
    child, program = pids(data, 2)
    os.kill(child, signal.SIGKILL)
    wait_for(lambda: not alive(program), "the program to end")


def test_a_job_that_kills_its_worker_is_given_up(db: Database, data: Path, start: Start) -> None:
    queue = JobQueue(db, retry_delays=(0.001,))
    queue.add("crash", "a", 1)
    queue.add("record", "b")
    start(queue)
    done(queue, ("record", "b"))
    job = queue.get("crash", "a")
    assert job is not None
    assert job.state == "failed"
    assert lines(data) == ["a", "a", "b"]


def ticks(data: Path) -> int:
    return len(lines(data, "ticks"))


def test_foreground_pauses_until_the_last_one_is_out(
    db: Database, data: Path, start: Start
) -> None:
    queue = JobQueue(db)
    queue.add("tick", "a")
    running = start(queue)
    wait_for(lambda: ticks(data) > 0, "the job to start")

    def paused() -> bool:
        child = running._child
        return child is not None and child.job is not None and child.time_left() is None

    with foreground():
        with foreground():
            wait_for(paused, "the pause")
            before = ticks(data)
        # The first release sends nothing, and the job has reported no end of the pause.
        assert running._child is not None
        assert running._child.paused
        time.sleep(0.1)
        assert paused()
        assert ticks(data) == before
        # Paused by itself, not by a signal.
        assert running.pid is not None
        state = Path(f"/proc/{running.pid}/stat").read_text().rpartition(")")[2].split()[0]
        assert state == "S"
    wait_for(lambda: ticks(data) > before, "the job to go on")
    (data / "a.go").touch()
    done(queue, ("tick", "a"))


def test_no_job_starts_during_a_transcode(db: Database, data: Path, start: Start) -> None:
    queue = JobQueue(db)
    with foreground():
        running = start(queue)  # the pause began before the child did
        wait_for(lambda: running.pid is not None, "the child")
        queue.add("record", "a")
        time.sleep(0.3)
        assert lines(data) == []
        assert running._child is not None
        assert running._child.paused
    done(queue, ("record", "a"))


def test_waiting_does_not_count_towards_the_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 1000.0
    monkeypatch.setattr(time, "monotonic", lambda: clock)
    events, report = os.pipe()
    child = worker._Child(cast("subprocess.Popen[bytes]", None), -1, events)

    def tell(event: bytes) -> float | None:
        os.write(report, event)
        assert child.read_events(job_limit=900)
        return child.time_left()

    assert child.time_left() is None
    assert tell(b"start 7 2\n") == 900
    assert child.job == (7, 2)
    clock += 100
    assert child.time_left() == 800
    assert tell(b"wait\n") is None
    clock += 5000
    assert tell(b"resu") is None
    assert tell(b"me\n") == 800
    clock += 801
    assert child.time_left() == -1
    assert tell(b"end\nstart 8 1\n") == 900
    os.close(report)
    assert not child.read_events(job_limit=900)
    os.close(events)


def test_foreground_is_released_by_an_error_and_a_cancelled_request() -> None:
    with contextlib.suppress(RuntimeError), foreground():
        raise RuntimeError
    assert worker._holders == 0

    async def request(inside: asyncio.Event) -> None:
        with foreground():
            inside.set()
            await asyncio.sleep(LIMIT)

    async def cancel_one_of_two() -> None:
        events = [asyncio.Event(), asyncio.Event()]
        tasks = [asyncio.create_task(request(event)) for event in events]
        for event in events:
            await event.wait()
        assert worker._holders == 2
        tasks[0].cancel()
        await asyncio.wait(tasks[:1])
        assert worker._holders == 1
        tasks[1].cancel()
        await asyncio.wait(tasks)

    asyncio.run(cancel_one_of_two())
    assert worker._holders == 0


def test_stopping_puts_a_cooperative_job_back(db: Database, data: Path, start: Start) -> None:
    queue = JobQueue(db)
    queue.add("hold", "a")
    running = start(queue, stop_grace=LIMIT)
    (child,) = pids(data, 1)
    running.stop()
    assert not alive(child)
    assert lines(data) == ["a started", "a stopped"]
    job = queue.get("hold", "a")
    assert job is not None
    assert (job.state, job.attempts, job.run_at) == ("queued", 0, 0)
    (data / "a.go").touch()
    running.start()
    done(queue, ("hold", "a"))


def test_stopping_during_a_pause(db: Database, data: Path, start: Start) -> None:
    queue = JobQueue(db)
    queue.add("hold", "a")
    running = start(queue, stop_grace=LIMIT)
    pids(data, 1)
    with foreground():
        running.stop()
    assert lines(data) == ["a started", "a stopped"]
    job = queue.get("hold", "a")
    assert job is not None
    assert (job.state, job.attempts) == ("queued", 0)


def test_stopping_ends_a_stubborn_job_and_its_program(
    db: Database, data: Path, start: Start
) -> None:
    queue = JobQueue(db)
    queue.add("stubborn", "a")
    running = start(queue, stop_grace=0.05)
    processes = pids(data, 2)
    running.stop()
    wait_for(lambda: not any(alive(pid) for pid in processes), "both processes to end")
    job = queue.get("stubborn", "a")
    assert job is not None
    assert (job.state, job.attempts) == ("queued", 0)


def test_stopping_right_after_starting(db: Database, start: Start) -> None:
    running = start(JobQueue(db))
    running.stop()
    running.stop()
    assert running.pid is None


PARENT = """
import pickle, sys, time
sys.path[:] = pickle.loads(bytes.fromhex(sys.argv[1]))
from fig.jobs.queue import JobQueue
from fig.jobs.worker import Worker
from tests.jobs.handlers import HANDLERS
db, settings = pickle.loads(bytes.fromhex(sys.argv[2]))
Worker(JobQueue(db), settings, HANDLERS).start()
time.sleep(600)
"""


def run_parent(arguments: Sequence[object]) -> subprocess.Popen[bytes]:
    encoded = [pickle.dumps(argument).hex() for argument in arguments]
    return subprocess.Popen([sys.executable, "-c", PARENT, *encoded])


def test_the_child_ends_when_the_server_is_killed(
    db: Database, settings: Settings, data: Path, start: Start
) -> None:
    queue = JobQueue(db)
    queue.add("stubborn", "a")
    with run_parent([sys.path, (db, settings)]) as parent:
        try:
            processes = pids(data, 2)
        finally:
            parent.kill()
    wait_for(lambda: not any(alive(pid) for pid in processes), "both processes to end")
    # The next server finds the job marked as running, and runs it again.
    start(queue, stop_grace=0.05)
    wait_for(lambda: len(lines(data, "pids")) == 2, "the job to run again")


def test_the_application_runs_the_worker(
    settings: Settings, db: Database, data: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(registry, "HANDLERS", HANDLERS)
    app = create_app(replace(settings, run_worker=True))
    app.state.jobs.add("hold", "a")
    for _ in range(2):  # an application can be started again
        (data / "pids").unlink(missing_ok=True)
        with TestClient(app) as client:
            (child,) = pids(data, 1)
            assert client.get("/api/health").status_code == 200
        assert not alive(child)


def test_the_worker_can_be_off(client: TestClient, db: Database) -> None:
    app = client.app
    app.state.jobs.add("scan", "all")  # type: ignore[attr-defined]
    assert worker._workers == []
    job = JobQueue(db).get("scan", "all")
    assert job is not None
    assert job.state == "queued"


def test_a_handler_can_be_called_without_a_worker(db: Database, settings: Settings) -> None:
    ctx = JobContext(db, settings)
    ctx.yield_to_foreground()
    ctx.jobs.add("record", "a")
    assert JobQueue(db).get("record", "a") is not None
