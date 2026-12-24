"""Real processes beside the test, for what must hold between processes.

A child runs a piece of Python and talks in lines. Tests order what happens by those
lines, never by how long something takes, so that a busy machine cannot fail them.
"""

import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager

# So that a mistake in a test cannot leave a child behind, or the test waiting for it.
_PREAMBLE = "import signal; signal.alarm(60)\n"


class Child:
    def __init__(self, code: str, *args: object) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-c", _PREAMBLE + code, *map(str, args)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

    def tell(self, line: str = "go") -> None:
        assert self.process.stdin is not None
        self.process.stdin.write(line + "\n")

    def hear(self) -> str:
        assert self.process.stdout is not None
        line = self.process.stdout.readline()
        assert line, "the child ended"
        return line.strip()

    def kill(self) -> None:
        """SIGKILL, and wait until the system has cleaned up."""
        self.process.kill()
        self.process.wait()


Start = Callable[..., Child]


@contextmanager
def children() -> Iterator[Start]:
    started: list[Child] = []

    def start(code: str, *args: object) -> Child:
        started.append(Child(code, *args))
        return started[-1]

    try:
        yield start
    finally:
        for child in started:
            child.kill()
            for pipe in (child.process.stdin, child.process.stdout):
                assert pipe is not None
                pipe.close()
