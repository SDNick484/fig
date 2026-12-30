"""Made-up sound, a clock that jumps, and stations without a network, for the hub's tests.

async def test() -> None:
    station = Station()                       # a station that sends what the test says
    hub = Hub(station.open)
    station.send(mp3(100))
    listener = await hub.join(ROW, n=1)
    await asyncio.sleep(3600)                 # takes no time

run(test())
"""

import asyncio
import selectors
from collections.abc import AsyncIterator, Coroutine
from types import TracebackType
from typing import Any, Self

from fig.radio.fetch import Kind, Reason, Refused
from fig.radio.stations import StationRow

ROW = StationRow(1, "Example Jazz", "http://radio.example.com/live", "mp3", 128)

MP3_SECONDS = 1152 / 48000  # 24 ms
MP3_BYTES = 384  # at 128 kbps


def row(station_id: int) -> StationRow:
    return StationRow(
        station_id, "Example Jazz", f"http://radio.example.com/{station_id}", "mp3", 0
    )


def mp3(count: int, first: int = 0) -> bytes:
    """Frames of 384 bytes and 24 ms. Each holds its number, so that no two are the same."""
    return b"".join(
        b"\xff\xfb\x94\x00" + n.to_bytes(4).rjust(8, b"\0") * 47 + bytes(4)
        for n in range(first, first + count)
    )


def adts(size: int, number: int = 0, *, hertz: int = 3, blocks: int = 0) -> bytes:
    """One frame of `size` bytes. `hertz` is the index of its rate: 3 is 48000, 6 is 24000."""
    word = 0xFFF << 44 | 1 << 40 | 1 << 38 | hertz << 34 | 2 << 30 | size << 13 | 0x7FF << 2
    return (word | blocks).to_bytes(7) + number.to_bytes(4) + bytes(size - 11)


class _Jump(selectors.DefaultSelector):
    """Instead of waiting, it says how long it would have waited."""

    now = 0.0

    def select(self, timeout: float | None = None) -> list[tuple[selectors.SelectorKey, int]]:
        assert timeout is not None, "everything waits, and nothing will come"
        self.now += max(timeout, 0)
        return super().select(0)


class _Loop(asyncio.SelectorEventLoop):
    def __init__(self) -> None:
        self._jump = _Jump()
        super().__init__(self._jump)

    def time(self) -> float:
        return self._jump.now


def run(test: Coroutine[Any, Any, None]) -> None:
    """Run it by a clock that jumps to the next thing to do. For tests without a real network,
    threads, or other processes, as the clock does not wait for those."""
    with asyncio.Runner(loop_factory=_Loop) as runner:
        runner.run(test)


def clock() -> float:
    return asyncio.get_running_loop().time()


class Connection:
    """What the fetcher would have opened."""

    def __init__(self, station: "Station") -> None:
        self._station = station
        self.kind: Kind = station.kind
        self.metaint = station.metaint
        self.name = ""
        self.bitrate = None
        self.stream = ""
        self.sent: asyncio.Queue[bytes | None] = asyncio.Queue()
        self.taken = 0  # bytes
        self.closed_at: float | None = None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.closed_at = clock()

    async def chunks(self) -> AsyncIterator[bytes]:
        while (data := await self.sent.get()) is not None:
            self.taken += len(data)
            yield data


class Station:
    """One that sends what it is told to. `refuses` is why the next tries fail."""

    def __init__(self, kind: Kind = "mp3", metaint: int | None = None) -> None:
        self.kind = kind
        self.metaint = metaint
        self.refuses: Reason | None = None
        self.takes = 0.0  # seconds to open
        self.first = b""  # what each connection begins with
        self.tried: list[float] = []
        self.addresses: list[str] = []
        self.connections: list[Connection] = []

    async def open(self, address: str) -> Any:
        self.tried.append(clock())
        self.addresses.append(address)
        refuses = self.refuses
        await asyncio.sleep(self.takes)
        if refuses:
            raise Refused(refuses)
        self.connections.append(Connection(self))
        if self.first:
            self.send(self.first)
        return self.connections[-1]

    @property
    def open_now(self) -> int:
        return sum(1 for connection in self.connections if connection.closed_at is None)

    def send(self, data: bytes) -> None:
        self.connections[-1].sent.put_nowait(data)

    def end(self) -> None:
        self.connections[-1].sent.put_nowait(None)

    async def live(self, seconds: float, first: int = 0) -> int:
        """Send as fast as it plays, 3 seconds at a time. Gives the number of the next frame."""
        for _ in range(round(seconds / 3)):
            self.send(mp3(125, first))
            first += 125
            await asyncio.sleep(3)
        return first
