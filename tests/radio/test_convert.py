"""Ogg to AAC, with the real ffmpeg."""

import asyncio
import os
import subprocess
import sys
import time
from collections.abc import AsyncGenerator, Callable, Coroutine
from contextlib import aclosing
from itertools import pairwise
from pathlib import Path
from typing import Any

import pytest

from fig.radio import convert as module
from fig.radio.convert import COMMAND, convert
from fig.radio.frames import Framer


def ogg(seconds: int, codec: str = "libvorbis", *more: str) -> bytes:
    source = ["-f", "lavfi", "-i", f"sine=duration={seconds}"]
    command = ["ffmpeg", "-v", "error", *source, *more, "-c:a", codec, "-f", "ogg", "-"]
    return subprocess.run(command, capture_output=True, check=True).stdout


async def parts(data: bytes, then: Callable[[], Coroutine[Any, Any, None]] | None = None) -> Any:
    for at in range(0, len(data), 5000):
        yield data[at : at + 5000]
    if then is not None:
        await then()


async def forever() -> None:
    await asyncio.sleep(3600)


async def everything(sound: AsyncGenerator[bytes]) -> bytes:
    async with asyncio.timeout(20), aclosing(convert(sound)) as converted:
        return b"".join([data async for data in converted])


def seconds(sound: bytes) -> float:
    return sum(frame.seconds for frame in Framer("aac").take(sound))


def children() -> list[int]:
    found = Path(f"/proc/self/task/{os.getpid()}/children").read_text().split()
    return [int(pid) for pid in found]


def test_the_command_reads_ogg_from_a_pipe_and_nothing_else() -> None:
    before = COMMAND[: COMMAND.index("-i") + 2]
    pairs = list(pairwise(before))
    assert ("-protocol_whitelist", "pipe") in pairs
    assert ("-format_whitelist", "ogg") in pairs
    assert ("-f", "ogg") in pairs
    assert ("-i", "pipe:0") in pairs


def test_it_becomes_aac() -> None:
    assert seconds(asyncio.run(everything(parts(ogg(5))))) == pytest.approx(5, abs=0.2)


def test_the_next_song_may_have_another_rate_and_other_channels() -> None:
    sound = ogg(3) + ogg(3, "libopus", "-ac", "2") + ogg(3, "libvorbis", "-ar", "22050")
    converted = asyncio.run(everything(parts(sound)))
    frames = Framer("aac").take(converted)
    assert {frame.data[2:4] for frame in frames} == {frames[0].data[2:4]}
    # It may give up at a change, and the station is then joined again.
    assert sum(frame.seconds for frame in frames) > 2.5


def test_sound_comes_while_the_station_goes_on() -> None:
    async def main() -> None:
        async with asyncio.timeout(20), aclosing(convert(parts(ogg(5), forever))) as converted:
            got = b""
            while seconds(got) < 3:
                got += await anext(converted)
            assert len(children()) == 1
        assert children() == []

    asyncio.run(main())


@pytest.mark.parametrize("junk", [b"", b"OggS" + bytes(20_000), b"#EXTM3U\nfile:///etc/passwd\n"])
def test_what_is_not_ogg_gives_nothing(junk: bytes) -> None:
    assert asyncio.run(everything(parts(junk))) == b""


def test_one_that_hangs_is_killed(monkeypatch: pytest.MonkeyPatch) -> None:
    # It takes nothing, gives nothing, and does not go when it is asked to.
    code = "import signal, time; signal.signal(15, signal.SIG_IGN); time.sleep(60)"
    monkeypatch.setattr(module, "COMMAND", [sys.executable, "-c", code])
    monkeypatch.setattr(module, "SILENT_SECONDS", 0.5)

    async def main() -> None:
        started = time.monotonic()
        assert await everything(parts(bytes(10**6), forever)) == b""
        assert time.monotonic() - started < 10
        assert children() == []

    asyncio.run(main())


def test_a_cancelled_one_leaves_nothing() -> None:
    async def main() -> None:
        task = asyncio.create_task(everything(parts(ogg(2), forever)))
        while not children():
            await asyncio.sleep(0.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert children() == []

    asyncio.run(main())


def test_without_ffmpeg_there_is_no_sound(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr(module, "COMMAND", ["/nowhere/ffmpeg"])
    assert asyncio.run(everything(parts(b"OggS"))) == b""
    assert "ffmpeg could not be started" in caplog.text
