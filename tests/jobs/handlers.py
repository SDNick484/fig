"""Handlers for the worker tests. They run in the child, and report through files.

Each writes to <data_dir>/<name>. Lines are appended in one write, so a test never
reads half of one.
"""

import ctypes
import json
import os
import signal
import subprocess
import sys
import time

from fig.jobs.worker import JobContext, JobStopped, RetryLater

HANDLERS = {
    name: f"tests.jobs.handlers:{name}"
    for name in (
        "record",
        "hold",
        "stubborn",
        "fail",
        "later",
        "crash",
        "describe",
        "add_more",
        "tick",
    )
} | {"broken": "tests.jobs.no_such_module:run"}


def note(ctx: JobContext, name: str, text: object) -> None:
    with (ctx.db.path.parent / name).open("a") as file:
        file.write(f"{text}\n")


def record(ctx: JobContext, key: str) -> None:
    note(ctx, "log", key)


def hold(ctx: JobContext, key: str) -> None:
    """Run until the file <key>.go exists."""
    note(ctx, "log", f"{key} started")
    note(ctx, "pids", os.getpid())
    try:
        while not (ctx.db.path.parent / f"{key}.go").exists():
            ctx.yield_to_foreground()
            time.sleep(0.005)
    except JobStopped:
        note(ctx, "log", f"{key} stopped")
        raise
    note(ctx, "log", f"{key} ended")


def stubborn(ctx: JobContext, key: str) -> None:
    """Ignore requests to stop, and run a program that ignores SIGTERM too."""
    program = subprocess.Popen(["sh", "-c", "trap '' TERM; while :; do sleep 1; done"])
    note(ctx, "pids", f"{os.getpid()} {program.pid}")
    program.wait()


def fail(ctx: JobContext, key: str) -> None:
    note(ctx, "log", key)
    raise ValueError("cannot read bad\udcffname")


def later(ctx: JobContext, key: str) -> None:
    """Ask for more time on the first runs, as many as the key says."""
    note(ctx, "log", key)
    if len((ctx.db.path.parent / "log").read_text().splitlines()) <= int(key):
        raise RetryLater(0.001)


def crash(ctx: JobContext, key: str) -> None:
    note(ctx, "log", key)
    os.kill(os.getpid(), signal.SIGKILL)


def describe(ctx: JobContext, key: str) -> None:
    ioprio_get = {"x86_64": 252, "aarch64": 31}.get(os.uname().machine)
    libc = ctypes.CDLL(None)
    about = {
        "nice": os.getpriority(os.PRIO_PROCESS, 0),
        "io_class": None if ioprio_get is None else libc.syscall(ioprio_get, 1, 0) >> 13,
        "modules": sorted(sys.modules),
        "music_dir": str(ctx.settings.music_dir),
        "program_files": subprocess.check_output(
            ["ls", "/proc/self/fd"], text=True, close_fds=False
        ).split(),
    }
    note(ctx, "about", json.dumps(about))


def add_more(ctx: JobContext, key: str) -> None:
    ctx.jobs.add("record", f"{key} from a handler")


def tick(ctx: JobContext, key: str) -> None:
    """Append a line for every step, and pause between steps when asked."""
    while not (ctx.db.path.parent / f"{key}.go").exists():
        ctx.yield_to_foreground()
        note(ctx, "ticks", key)
        time.sleep(0.005)
