"""Runs the queued jobs, one at a time, in a low priority child process.

In the web process, a Worker owns the child: a thread starts it, watches it,
stops a job that runs too long, and replaces a child that died. The two talk
through two pipes:

- commands, one byte each: pause, resume, look for a new job, and quit. The end of
  the pipe means that the web process is gone, and the child kills itself.
- events, one line each: a job started or ended, or began or ended a pause. The end
  of the pipe means that the child is gone.

The child is a new interpreter, not a fork, because the web process has threads.
It imports a handler's module when the first job of that kind runs.
"""

import contextlib
import ctypes
import logging
import os
import pickle
import selectors
import signal
import sqlite3
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, NoReturn

from fig.config import Settings
from fig.db import Database
from fig.jobs import registry
from fig.jobs.queue import Job, JobQueue
from fig.registry import resolve

log = logging.getLogger(__name__)

JOB_LIMIT = 15 * 60.0
STOP_GRACE = 3.0  # for a job to reach yield_to_foreground() when the app stops
KILL_GRACE = 1.0  # between SIGTERM and SIGKILL
_LONGEST_BACKOFF = 60.0
_LONGEST_IDLE = 60.0  # look at the queue this often even if nothing wakes the child

_PAUSE, _RESUME, _WAKE, _QUIT = b"p", b"r", b"w", b"q"


# For handlers.


class RetryLater(Exception):
    """Raised by a handler to run again after a delay. It does not count as a failure."""

    def __init__(self, seconds: float) -> None:
        super().__init__(seconds)
        self.seconds = seconds


class JobStopped(BaseException):
    """Raised by yield_to_foreground() when the app stops. The job runs again next time.

    Not an Exception, so a handler that catches those does not hold up the stop.
    """


@dataclass(frozen=True, slots=True)
class JobContext:
    """What a handler gets. Without a pause function, as in a test, it never waits."""

    db: Database
    settings: Settings
    pause: Callable[[], None] = field(default=lambda: None, repr=False)

    @property
    def jobs(self) -> JobQueue:
        """The queue, for adding more jobs."""
        return JobQueue(self.db)

    def yield_to_foreground(self) -> None:
        """Wait while a transcode runs. Costs next to nothing when none does.

        Call it often, about once a second or for each file, and never inside a
        db.write() block, which would lock the database during the wait.
        """
        self.pause()


# A handler must be safe to run again after it was cut off at any point. Programs
# it starts must stay in its process group, or they are not stopped with it.
Handler = Callable[[JobContext, str], None]


# The web process.

# Guards the names below and every worker's command pipe. It is reentrant because
# the garbage collector can end an abandoned foreground() at any moment, even in a
# thread that holds the lock.
_lock = threading.RLock()
_holders = 0
_workers: list["Worker"] = []


@contextlib.contextmanager
def foreground() -> Iterator[None]:
    """Make background jobs wait. Any number may hold it, and the last one out resumes them."""
    global _holders
    with _lock:
        _holders += 1
    try:
        _sync_workers()
        yield
    finally:
        with _lock:
            _holders -= 1
        _sync_workers()


def _sync_workers() -> None:
    with _lock:
        for worker in list(_workers):
            worker.sync_pause()


class _Child:
    """The web process's side of one child."""

    def __init__(self, process: subprocess.Popen[bytes], commands: int, events: int) -> None:
        self.process = process
        self.commands = commands
        self.events = events
        self.paused = True  # until it is told otherwise, so that it starts no job too early
        self.job: tuple[int, int] | None = None  # id and run
        self.finished_one = False
        self._left = 0.0
        self._since: float | None = None
        self._partial = b""

    def send(self, command: bytes) -> bool:
        try:
            os.write(self.commands, command)
        except OSError:
            # Gone, or it has read nothing for 64 KiB of commands. Either way it is
            # about to be replaced, and the next child is told the current state.
            return False
        return True

    def read_events(self, job_limit: float) -> bool:
        """Take in what the child reports. False when the child is gone."""
        data = os.read(self.events, 4096)
        *lines, self._partial = (self._partial + data).split(b"\n")
        for line in lines:
            now = time.monotonic()
            match line.split():
                case [b"start", job_id, run]:
                    self.job = int(job_id), int(run)
                    self._left, self._since = job_limit, now
                case [b"wait"] if self._since is not None:
                    self._left -= now - self._since
                    self._since = None
                case [b"resume"]:
                    self._since = now
                case [b"end"]:
                    self.job = self._since = None
                    self.finished_one = True
        return bool(data)

    def time_left(self) -> float | None:
        """Of the running job. None without one, and while it waits for a transcode."""
        if self._since is None:
            return None
        return self._left - (time.monotonic() - self._since)

    def signal_group(self, number: signal.Signals) -> None:
        # The child is only reaped after the last signal, so the id is still its own.
        with contextlib.suppress(ProcessLookupError):
            os.killpg(self.process.pid, number)


class Worker:
    """Keeps one child running between start() and stop()."""

    def __init__(
        self,
        queue: JobQueue,
        settings: Settings,
        handlers: Mapping[str, str] | None = None,
        *,
        job_limit: float = JOB_LIMIT,
        stop_grace: float = STOP_GRACE,
    ) -> None:
        self._queue = queue
        self._settings = settings
        self._handlers = registry.HANDLERS if handlers is None else handlers
        self._job_limit = job_limit
        self._stop_grace = stop_grace
        self._child: _Child | None = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()
        self._stop_pipe = (-1, -1)
        queue.on_add = self.wake

    @property
    def pid(self) -> int | None:
        with _lock:
            return None if self._child is None else self._child.process.pid

    def start(self) -> None:
        if self._thread is not None:
            raise RuntimeError("the worker is already started")
        self._stopping.clear()
        self._stop_pipe = os.pipe()
        self._thread = threading.Thread(target=self._supervise, name="fig-worker", daemon=True)
        with _lock:
            _workers.append(self)
        self._thread.start()

    def stop(self) -> None:
        """Stop the child and everything it started. Takes a few seconds at most."""
        if self._thread is None:
            return
        self._stopping.set()
        os.write(self._stop_pipe[1], b"x")
        self._thread.join()
        self._thread = None
        with _lock:
            _workers.remove(self)
        for fd in self._stop_pipe:
            os.close(fd)

    def wake(self) -> None:
        """Tell the child that there is a new job."""
        with _lock:
            if self._child is not None:
                self._child.send(_WAKE)

    def sync_pause(self) -> None:
        """Tell the child if background work should wait, unless it knows."""
        with _lock:
            child = self._child
            # A loop, because the collector may change _holders during the send.
            while child is not None and child.paused != (pause := _holders > 0):
                if not child.send(_PAUSE if pause else _RESUME):
                    break
                child.paused = pause

    def _supervise(self) -> None:
        bad_children = 0
        while not self._stopping.is_set():
            healthy = False
            try:
                self._queue.recover()
                healthy = self._run_child()
            except Exception:  # such as a full disk. Nothing may end this thread.
                log.exception("the job worker could not be run")
            if self._stopping.is_set():
                break
            # The first replacement starts at once.
            bad_children = 0 if healthy else bad_children + 1
            if bad_children > 1:
                self._stopping.wait(min(_LONGEST_BACKOFF, 2.0 ** (bad_children - 2)))
        try:
            self._queue.release()
        except (OSError, sqlite3.Error):
            log.exception("the interrupted job could not be put back")

    def _run_child(self) -> bool:
        """Run one child to its end. True if it was of any use."""
        child = self._spawn()
        started = time.monotonic()
        try:
            too_long = self._watch(child)
        finally:
            status = self._end(child)
        if too_long and child.job is not None:
            log.warning("a job ran longer than %g seconds and was stopped", self._job_limit)
            self._queue.fail(*child.job, f"stopped after running for {self._job_limit:g} seconds")
        elif not self._stopping.is_set():
            log.error("the job worker died with status %s", status)
        return too_long or child.finished_one or time.monotonic() - started > _LONGEST_BACKOFF

    def _spawn(self) -> _Child:
        setup = pickle.dumps(
            {
                "path": sys.path,
                "db": self._queue.db.path,
                "retry_delays": self._queue.retry_delays,
                "settings": self._settings,
                "handlers": dict(self._handlers),
            }
        )
        commands_in, commands_out = os.pipe()
        events_in, events_out = os.pipe()
        code = f"from fig.jobs.worker import child_main; child_main({commands_in}, {events_out})"
        try:
            # A process group, to signal the child together with what it starts. Not a
            # session: Linux may schedule each session as a unit, which undoes nice.
            process = subprocess.Popen(  # noqa: S603
                [sys.executable, "-c", code],
                stdin=subprocess.PIPE,
                pass_fds=(commands_in, events_out),
                process_group=0,
            )
        except BaseException:
            os.close(commands_out)
            os.close(events_in)
            raise
        finally:
            os.close(commands_in)
            os.close(events_out)
        os.set_blocking(commands_out, False)
        child = _Child(process, commands_out, events_in)
        assert process.stdin is not None  # noqa: S101
        # A child that dies this early is noticed by _watch.
        with contextlib.suppress(OSError), process.stdin as stdin:
            stdin.write(setup)
        with _lock:
            self._child = child
            self.sync_pause()
        return child

    def _watch(self, child: _Child) -> bool:
        """Wait until the child dies, has to go, or has quit. True if its job took too long."""
        quit_by: float | None = None
        with selectors.DefaultSelector() as selector:
            selector.register(child.events, selectors.EVENT_READ)
            selector.register(self._stop_pipe[0], selectors.EVENT_READ)
            while True:
                left = child.time_left() if quit_by is None else quit_by - time.monotonic()
                if left is not None and left <= 0:
                    return quit_by is None
                ready = {key.fd for key, _ in selector.select(left)}
                if self._stop_pipe[0] in ready:
                    selector.unregister(self._stop_pipe[0])
                    quit_by = time.monotonic() + self._stop_grace
                    with _lock:
                        child.send(_QUIT)
                if child.events in ready and not child.read_events(self._job_limit):
                    return False

    def _end(self, child: _Child) -> int:
        """Leave nothing of the child's process group, and return the child's status."""
        child.signal_group(signal.SIGTERM)
        with selectors.DefaultSelector() as selector:
            selector.register(child.events, selectors.EVENT_READ)
            give_up = time.monotonic() + KILL_GRACE
            while (left := give_up - time.monotonic()) > 0:
                if selector.select(left) and not os.read(child.events, 4096):
                    break
        child.signal_group(signal.SIGKILL)
        status = child.process.wait()
        with _lock:
            self._child = None
            os.close(child.commands)
        os.close(child.events)
        return status


# The child process.


class _Link:
    """The child's side of the two pipes."""

    def __init__(self, commands: int, events: int) -> None:
        self._commands = commands
        self._events = events
        self.stopping = False
        self.wake = threading.Event()
        self.unpaused = threading.Event()  # set by the first command

    def listen(self) -> None:
        while data := os.read(self._commands, 4096):
            for command in data:
                if command == _PAUSE[0] and not self.stopping:
                    self.unpaused.clear()
                elif command == _RESUME[0]:
                    self.unpaused.set()
                elif command == _WAKE[0]:
                    self.wake.set()
                elif command == _QUIT[0]:
                    self.stopping = True
                    self.unpaused.set()
                    self.wake.set()
        # The web process is gone. Its successor may start at once, so do not linger.
        os.killpg(os.getpgrp(), signal.SIGKILL)

    def report(self, event: str) -> None:
        os.write(self._events, event.encode() + b"\n")

    def yield_to_foreground(self) -> None:
        if not self.unpaused.is_set():
            self.report("wait")
            self.unpaused.wait()
            self.report("resume")
        if self.stopping:
            raise JobStopped


def child_main(commands: int, events: int) -> NoReturn:
    """Run jobs until told to quit."""
    # Before the thread starts: Linux sets both for a thread, and new threads inherit them.
    _lower_priority()
    for fd in (commands, events):
        os.set_inheritable(fd, False)
    setup: dict[str, Any] = pickle.load(sys.stdin.buffer)  # noqa: S301 (from our parent)
    sys.path[:] = setup["path"]
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(name)s: %(message)s")

    link = _Link(commands, events)
    threading.Thread(target=link.listen, name="fig-commands", daemon=True).start()
    queue = JobQueue(Database(setup["db"]), setup["retry_delays"])
    context = JobContext(queue.db, setup["settings"], link.yield_to_foreground)
    while not link.stopping:
        link.unpaused.wait()
        link.wake.clear()  # before looking, so that a job added meanwhile is not missed
        if link.stopping:
            break
        job = queue.claim()
        if job is None:
            due = queue.seconds_until_due()
            link.wake.wait(_LONGEST_IDLE if due is None else min(due, _LONGEST_IDLE))
            continue
        link.report(f"start {job.id} {job.run}")
        _run_job(queue, job, setup["handlers"], context)
        link.report("end")
    sys.exit(0)


def _run_job(queue: JobQueue, job: Job, handlers: Mapping[str, str], context: JobContext) -> None:
    try:
        if job.kind not in handlers:
            raise LookupError(f"no handler for {job.kind!r} jobs")
        handler: Any = resolve(handlers[job.kind])
        handler(context, job.key)
    except JobStopped:
        queue.release()
    except RetryLater as later:
        queue.postpone(job, later.seconds)
    except Exception as error:
        log.exception("a %s job failed", job.kind)
        queue.fail(job.id, job.run, f"{type(error).__name__}: {error}")
    else:
        queue.finish(job)


def _lower_priority() -> None:
    """The lowest CPU priority, and the disk only when nobody else wants it."""
    with contextlib.suppress(OSError):
        os.nice(19)
    # The C libraries have no function for ioprio_set, so it goes by its number.
    number = {"x86_64": 251, "aarch64": 30}.get(os.uname().machine)
    if sys.platform == "linux" and number is not None and sys.maxsize > 2**32:
        who_process, this_thread, idle_class = 1, 0, 3 << 13
        ctypes.CDLL(None).syscall(number, who_process, this_thread, idle_class)
