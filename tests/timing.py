"""Speed limits that hold also when the machine is busy with something else."""

import time
from collections.abc import Callable


def quick[T](call: Callable[[], T], seconds: float, what: str) -> T:
    """What `call` returns, which has to take less than `seconds`.

    The other tests share the processor, so a slow try is made again, up to five in all.
    What is slow in itself is slow each time, and fails.
    """
    taken: list[float] = []
    while len(taken) < 5:
        started = time.perf_counter()
        result = call()
        taken.append(time.perf_counter() - started)
        if taken[-1] < seconds:
            return result
    tries = ", ".join(f"{one:.3f}" for one in taken)
    raise AssertionError(f"{what}: {tries} s, and not under {seconds} s")
