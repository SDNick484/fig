"""Convert a station's Ogg sound to AAC with ffmpeg, as it comes.

ffmpeg reads from a pipe and never from the network, and may take nothing for anything but Ogg.
"""

import asyncio
import contextlib
import logging
import os
import signal
from asyncio.subprocess import DEVNULL, PIPE
from collections.abc import AsyncGenerator

log = logging.getLogger(__name__)

SILENT_SECONDS = 20.0  # without any sound from ffmpeg, as for a station that sends nothing
_READ = 16 * 1024

# fmt: off
COMMAND = [
    "ffmpeg", "-nostdin", "-v", "quiet",
    "-protocol_whitelist", "pipe", "-format_whitelist", "ogg",
    # Its usual five seconds of looking at the sound would be heard as a wait.
    "-analyzeduration", "500000", "-threads", "1", "-f", "ogg", "-i", "pipe:0",
    # The same rate and channels for the whole stream, also where the next song has others.
    "-map", "0:a:0", "-map_metadata", "-1", "-ar", "48000", "-ac", "2",
    "-c:a", "aac", "-b:a", "128k", "-threads", "1", "-flush_packets", "1", "-f", "adts", "pipe:1",
]
# fmt: on


async def convert(sound: AsyncGenerator[bytes]) -> AsyncGenerator[bytes]:
    """The sound as ADTS. Close it to end ffmpeg, as `contextlib.aclosing` does.

    It ends with the station, when ffmpeg gives up, and when ffmpeg hangs.
    """
    try:
        # A group of its own, so that Ctrl-C in a terminal reaches only the server.
        process = await asyncio.create_subprocess_exec(
            *COMMAND, stdin=PIPE, stdout=PIPE, stderr=DEVNULL, process_group=0
        )
    except OSError as error:
        log.error("ffmpeg could not be started: %s", error.strerror)
        return
    assert process.stdin is not None and process.stdout is not None  # noqa: S101
    stdin, stdout = process.stdin, process.stdout

    async def feed() -> None:
        async with contextlib.aclosing(sound):
            # ffmpeg may end first.
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                async for data in sound:
                    stdin.write(data)
                    await stdin.drain()
        stdin.close()

    feeding = asyncio.create_task(feed())
    try:
        while True:
            try:
                async with asyncio.timeout(SILENT_SECONDS):
                    data = await stdout.read(_READ)
            except TimeoutError:
                return
            if not data:
                return
            yield data
    finally:
        feeding.cancel()
        if process.returncode is None:
            # Not process.kill(), which may take the exit code from the event loop.
            with contextlib.suppress(ProcessLookupError):
                os.killpg(process.pid, signal.SIGKILL)
        # Its result is taken, so that nothing is said about an error in it.
        await asyncio.gather(feeding, process.wait(), return_exceptions=True)
