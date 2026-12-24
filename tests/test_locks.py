import subprocess
import threading
import time
from pathlib import Path

import pytest

from fig.locks import Busy, exclusive
from tests.processes import Start

HOLD = """
import sys
from pathlib import Path
from fig.locks import exclusive

print("asking", flush=True)
with exclusive(Path(sys.argv[1]), 50):
    print("held", flush=True)
    sys.stdin.readline()
"""


@pytest.fixture
def path(tmp_path: Path) -> Path:
    return tmp_path / "locks" / "a.lock"


def wait_for_a_waiter(path: Path) -> None:
    """Until another process or thread is the next in line."""
    end = time.monotonic() + 30
    while time.monotonic() < end:
        try:
            with exclusive(path.with_name(path.name + ".next"), 0):
                pass
        except Busy:
            return
        time.sleep(0.005)
    pytest.fail("nobody waits")


def test_another_process_is_kept_out_until_it_ends(start: Start, path: Path) -> None:
    child = start(HOLD, path)
    assert [child.hear(), child.hear()] == ["asking", "held"]
    with pytest.raises(Busy), exclusive(path, 0.05):
        pass
    child.tell()
    with exclusive(path, 30):
        pass


def test_a_killed_process_leaves_no_lock(start: Start, path: Path) -> None:
    holder = start(HOLD, path)
    assert [holder.hear(), holder.hear()] == ["asking", "held"]
    waiter = start(HOLD, path)
    assert waiter.hear() == "asking"
    wait_for_a_waiter(path)
    waiter.kill()  # while it was the next in line
    holder.kill()  # while it held the lock
    with exclusive(path, 0):  # at once
        pass


def test_who_waits_goes_before_the_holder_asks_again(start: Start, path: Path) -> None:
    with exclusive(path, 0):
        child = start(HOLD, path)
        assert child.hear() == "asking"
        wait_for_a_waiter(path)
    with pytest.raises(Busy), exclusive(path, 0):
        pass
    assert child.hear() == "held"


def test_threads_exclude_each_other(path: Path) -> None:
    inside, most = 0, 0

    def work() -> None:
        nonlocal inside, most
        with exclusive(path, 30):
            inside += 1
            most = max(most, inside)
            time.sleep(0.002)
            inside -= 1

    threads = [threading.Thread(target=work) for _ in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert most == 1


def test_an_error_in_the_block_frees_the_lock(path: Path) -> None:
    with pytest.raises(KeyError), exclusive(path, 0):
        raise KeyError
    with exclusive(path, 0):
        pass


def test_a_program_started_meanwhile_does_not_keep_the_lock(path: Path) -> None:
    with exclusive(path, 0):
        program = subprocess.Popen(["sleep", "30"], close_fds=False)
    try:
        with exclusive(path, 0):
            pass
    finally:
        program.kill()
        program.wait()
