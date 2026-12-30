"""Whole frames of MP3 and AAC, and the last two minutes of them.

A browser can begin at any frame, and a frame says for how long it plays. So a station's sound
is counted in bytes and in seconds from its first frame on, and never by the clock.
"""

import re
from bisect import bisect_left, bisect_right
from typing import Literal, NamedTuple

MAX_WITHOUT = 64 * 1024  # bytes in a row that belong to no frame
KEPT_SECONDS = 120.0
KEPT_BYTES = 6 * 1024 * 1024

Coding = Literal["mp3", "aac"]


class Frame(NamedTuple):
    data: bytes
    seconds: float


class NoFrames(Exception):
    """What the station sends is not the sound that it should be."""


class _Head(NamedTuple):
    length: int  # in bytes, with the head
    seconds: float
    same: int  # what all frames of one encoder have in common


# Where a frame may begin. It leaves the search to the regular expression engine.
_BEGIN = {
    "mp3": re.compile(rb"\xff[\xe2\xe3\xf2\xf3\xfa\xfb][\x10-\xef]"),  # layer 3, with a bit rate
    "aac": re.compile(rb"\xff[\xf0\xf1\xf8\xf9]"),
}
_HEAD_BYTES = {"mp3": 4, "aac": 7}

_KBPS_1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_KBPS_2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)
_HERTZ_MP3 = (44100, 48000, 32000)
_HERTZ_AAC = (
    96000, 88200, 64000, 48000, 44100, 32000, 24000, 22050, 16000, 12000, 11025, 8000, 7350,
)  # fmt: skip


def _mp3_head(data: bytes, at: int) -> _Head | None:
    word = int.from_bytes(data[at : at + 4])
    version, layer = word >> 19 & 3, word >> 17 & 3
    rate, hertz = word >> 12 & 15, word >> 10 & 3
    if word >> 21 != 0x7FF or version == 1 or layer != 1 or rate in (0, 15) or hertz == 3:
        return None
    first = version == 3  # MPEG 1. The others are 2 and 2.5, with half as much in a frame.
    per_second = _HERTZ_MP3[hertz] >> (0 if first else 1 if version == 2 else 2)
    samples = 1152 if first else 576
    bits = (_KBPS_1 if first else _KBPS_2)[rate] * 1000
    length = samples // 8 * bits // per_second + (word >> 9 & 1)
    return _Head(length, samples / per_second, word & 0xFFFE0C00)


def _adts_head(data: bytes, at: int) -> _Head | None:
    word = int.from_bytes(data[at : at + 7])
    hertz = word >> 34 & 15
    if word >> 44 != 0xFFF or word >> 41 & 3 or hertz >= len(_HERTZ_AAC):
        return None
    length = word >> 13 & 0x1FFF
    if length <= (7 if word >> 40 & 1 else 9):
        return None
    # With SBR this is the rate of the core, and 1024 samples at that rate last as long as the
    # 2048 that come out.
    blocks = (word & 3) + 1
    return _Head(length, blocks * 1024 / _HERTZ_AAC[hertz], word >> 34)


class Framer:
    """Finds the frames in a stream, and leaves out what is between them."""

    def __init__(self, coding: Coding) -> None:
        self._begin = _BEGIN[coding]
        self._head = _mp3_head if coding == "mp3" else _adts_head
        self._head_bytes = _HEAD_BYTES[coding]
        self._data = b""
        self._follows = False  # the data begins where a frame ended
        self._without = 0

    def take(self, data: bytes) -> list[Frame]:
        """The frames that are complete with this much more. Raises NoFrames.

        A frame waits for the head of the one that follows, which shows that it is one, and
        that it is not cut short.
        """
        data = self._data + data
        found: list[Frame] = []
        at = 0
        while True:
            begin = at if self._follows else self._search(data, at)
            self._skip(begin - at)
            at = begin
            if at + self._head_bytes > len(data):
                break
            head = self._head(data, at)
            if head is None:
                self._follows = False
                self._skip(1)
                at += 1
                continue
            end = at + head.length
            if end + self._head_bytes > len(data):
                break
            after = self._head(data, end)
            whole = after is not None and (self._follows or after.same == head.same)
            if not whole and self._follows:
                # The last one before something else, or one that another cuts short?
                cut = self._pair(data, at + 1, end)
                if cut is None:
                    break
                whole = not cut
            if not whole:
                self._follows = False
                self._skip(1)
                at += 1
                continue
            found.append(Frame(data[at:end], head.seconds))
            self._without = 0
            self._follows = after is not None
            at = end
        self._data = data[at:]
        return found

    def _skip(self, count: int) -> None:
        self._without += count
        if self._without >= MAX_WITHOUT:
            raise NoFrames

    def _search(self, data: bytes, at: int) -> int:
        """Where the next frame may begin. The last bytes may be the first half of a head."""
        match = self._begin.search(data, at)
        return match.start() if match else max(at, len(data) - 2)

    def _pair(self, data: bytes, at: int, end: int) -> bool | None:
        """Whether two frames in a row begin before `end`. None if more data is needed."""
        while (match := self._begin.search(data, at, end + 2)) and match.start() < end:
            at = match.start()
            if at + self._head_bytes > len(data):
                return None
            head = self._head(data, at)
            if head is not None:
                follows = at + head.length
                if follows + self._head_bytes > len(data):
                    return None
                after = self._head(data, follows)
                if after is not None and after.same == head.same:
                    return True
            at += 1
        return False


class Kept:
    """The last of a station's frames. Places in it are bytes since the station began."""

    def __init__(self) -> None:
        self._frames: list[bytes] = []
        # Where and when each frame begins, and after the last one, where and when it ends.
        self._places = [0]
        self._times = [0.0]

    @property
    def start(self) -> int:
        return self._places[0]

    @property
    def end(self) -> int:
        return self._places[-1]

    @property
    def start_time(self) -> float:
        return self._times[0]

    @property
    def end_time(self) -> float:
        return self._times[-1]

    def add(self, frames: list[Frame]) -> None:
        for data, seconds in frames:
            self._frames.append(data)
            self._places.append(self._places[-1] + len(data))
            self._times.append(self._times[-1] + seconds)
        # Frames that ended too long ago, and as many more as do not fit.
        old = bisect_right(self._times, self._times[-1] - KEPT_SECONDS) - 1
        large = bisect_left(self._places, self._places[-1] - KEPT_BYTES)
        self._drop(max(old, large))

    def clear(self) -> None:
        self._drop(len(self._frames))

    def _drop(self, count: int) -> None:
        if count > 0:
            del self._frames[:count], self._places[:count], self._times[:count]

    def read(self, place: int, most: int) -> bytes:
        """The sound from a place that is kept, to the end of a frame, and about `most` bytes."""
        first = bisect_right(self._places, place) - 1
        last = max(first + 1, bisect_right(self._places, place + most) - 1)
        return b"".join(self._frames[first:last])[place - self._places[first] :]

    def frame_at(self, time: float) -> int:
        """Where the frame begins that plays at a time. At the end it is the next one."""
        return self._places[max(bisect_right(self._times, time) - 1, 0)]

    def last(self, seconds: float) -> int:
        """Where the first frame begins that is no older than this."""
        index = bisect_left(self._times, self._times[-1] - seconds)
        return self._places[index]

    def time_at(self, place: int) -> float:
        """When a place plays. An estimate from the bit rate, where it is not kept any more."""
        if place < self.start:
            seconds, size = self.end_time - self.start_time, self.end - self.start
            return self.start_time - (self.start - place) * (seconds / size if size else 0)
        return self._times[bisect_right(self._places, place) - 1]
