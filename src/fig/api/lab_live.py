"""A live test stream for the radio lab page at /lab/radio.

It stands in for a radio station: it never ends by itself, has no length, and is sent as fast
as it plays, after a short burst. Everybody hears the same moment. What each device asked for
is kept in memory, because the ranges a device asks for are half of what the lab is there to
learn.
"""

import asyncio
import re
import time
from collections import deque
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response
from fastapi.responses import StreamingResponse

from fig.api.lab import lab_file
from fig.api.models import ApiModel
from fig.errors import ApiError

router = APIRouter()

# Names of this module's own, so that a test can move its clock and no other.
_clock = time.time
_steady = time.monotonic
_sleep = asyncio.sleep

# Six steps of eight seconds, each higher than the last, with a beat every second. Whole numbers
# of cycles fit each step, so neither a step nor the start over is heard as a click, and a click
# that is heard is the player's.
LOOP_SECONDS = 48
_SOURCE = (
    "aevalsrc=exprs='0.25*(0.5+0.5*lt(mod(t,1),0.1))"
    "*sin(2*PI*t*(220+55*mod(floor(t/8),6)))':sample_rate=48000:channel_layout=mono"
)
# The type to send, the length of a frame in samples, and what ffmpeg is told. Both
# kinds have a whole number of frames in the loop.
SOUNDS: dict[str, tuple[str, int, tuple[str, ...]]] = {
    "live.mp3": (
        "audio/mpeg",
        1152,
        ("-ac", "2", "-c:a", "libmp3lame", "-b:a", "128k", "-reservoir", "0",
         "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3"),
    ),
    "live.aac": (
        "audio/aac",
        1024,
        ("-ac", "2", "-c:a", "aac", "-b:a", "96k", "-f", "adts"),
    ),
}  # fmt: skip
# The encoder's own silence at the start is left out of the loop.
_SKIP_FRAMES = 10
BURST_SECONDS = 4
STEP_SECONDS = 0.25
# A listener this far behind is dropped, as a real station would.
BEHIND_SECONDS = 15
LONGEST_SECONDS = 1800
# The length that is made up for a sound that has none.
MADE_UP_LENGTH = 100_000_000_000
# A range up to this long is a question about the file, not a wish to play it.
PROBE_BYTES = 65_536
NAME_SECONDS = 10
_RANGE = re.compile(r"bytes=(\d{1,15})-(\d{0,15})")


class LiveRequest(ApiModel):
    at: int
    file: str
    answer: str
    range: str | None
    status: int
    seconds: float = 0
    bytes: int = 0
    ended_by: Literal["open", "device", "server", "too slow"] = "open"


class LiveName(ApiModel):
    name: str


_requests: deque[LiveRequest] = deque(maxlen=100)


def frames(data: bytes, name: str) -> list[bytes]:
    """The frames of a sound file, whole, so that a stream can begin and repeat at one."""
    found = []
    at = 0
    while at + 7 <= len(data):
        if data[at] != 0xFF or data[at + 1] & 0xE0 != 0xE0:
            raise ValueError(f"no frame at {at}")
        if name.endswith(".mp3"):
            size = 384  # 128 kbps at 48 kHz, always
        else:
            size = (data[at + 3] & 3) << 11 | data[at + 4] << 3 | data[at + 5] >> 5
        found.append(data[at : at + size])
        at += size
    return found


def _loop(data_dir: Path, name: str) -> list[bytes]:
    _, samples, options = SOUNDS[name]
    path = lab_file(data_dir, name, _SOURCE, LOOP_SECONDS + 1, options)
    count = LOOP_SECONDS * 48000 // samples
    return frames(path.read_bytes(), name)[_SKIP_FRAMES : _SKIP_FRAMES + count]


async def _live(sound: list[bytes], note: LiveRequest, seconds: int) -> AsyncIterator[bytes]:
    began = _steady()
    per_second = len(sound) / LOOP_SECONDS
    first = int((_clock() - BURST_SECONDS) * per_second)
    sent = 0
    note.ended_by = "device"  # unless the loop below comes to its end
    try:
        while True:
            passed = _steady() - began
            if passed >= seconds:
                note.ended_by = "server"
                return
            due = int((passed + BURST_SECONDS) * per_second)
            if due - sent > (BURST_SECONDS + BEHIND_SECONDS) * per_second:
                note.ended_by = "too slow"
                return
            if due > sent:
                piece = b"".join(sound[(first + at) % len(sound)] for at in range(sent, due))
                sent = due
                yield piece
                note.bytes += len(piece)
            await _sleep(STEP_SECONDS)
    finally:
        note.seconds = round(_steady() - began, 1)


@router.get("/api/lab/live/now")
def now() -> LiveName:
    """The name of the song, which changes often enough to watch it."""
    return LiveName(name=f"Test song {int(_clock() / NAME_SECONDS) % 100}")


@router.get("/api/lab/live/requests")
def requests() -> list[LiveRequest]:
    return list(_requests)


@router.get("/api/lab/live/{answer}/{name}")
async def live(
    answer: Literal["whole", "partial"],
    name: str,
    request: Request,
    cut: Annotated[int, Query(ge=1, le=LONGEST_SECONDS)] = LONGEST_SECONDS,
) -> Response:
    """The stream. `whole` ignores a range, and `partial` makes up a length to answer one."""
    if name not in SOUNDS:
        raise ApiError(404, "not_found", "No such stream")
    sound = await asyncio.to_thread(_loop, request.app.state.settings.data_dir, name)
    asked = request.headers.get("range")
    headers = {"Cache-Control": "no-store"}
    status = 200
    probe = None
    found = _RANGE.fullmatch(asked or "")
    if answer == "partial":
        headers["Accept-Ranges"] = "bytes"
        if found and int(found[1]) < MADE_UP_LENGTH:
            start = int(found[1])
            last = min(int(found[2] or MADE_UP_LENGTH), MADE_UP_LENGTH - 1)
            if last >= start:
                status = 206
                headers["Content-Range"] = f"bytes {start}-{last}/{MADE_UP_LENGTH}"
                if last - start < PROBE_BYTES:
                    probe = last - start + 1
    note = LiveRequest(
        at=int(_clock() * 1000),
        file=name,
        answer=answer,
        range=asked[:100] if asked else None,
        status=status,
    )
    _requests.append(note)
    media_type = SOUNDS[name][0]
    if probe is not None:
        note.bytes, note.ended_by = probe, "server"
        body = b"".join(sound)
        body = (body * (probe // len(body) + 1))[:probe]
        return Response(body, status, headers, media_type)
    return StreamingResponse(_live(sound, note, cut), status, headers, media_type)
