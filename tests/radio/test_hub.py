"""The hub: who gets what of a station, and when stations are joined and closed.

The clock jumps (see made_up.py), so that minutes take no time.
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from typing import Any

import pytest

from fig.radio import hub as hub_module
from fig.radio.fetch import Reason
from fig.radio.hub import MOST_STREAMS, CannotPlay, Hub, Listener
from tests.radio.made_up import (
    MP3_BYTES,
    MP3_SECONDS,
    ROW,
    Station,
    adts,
    clock,
    mp3,
    row,
    run,
)
from tests.radio.station import with_names


class Browser:
    """Takes what a listener gets, until it is told to stop."""

    def __init__(self, listener: Listener) -> None:
        self.listener = listener
        self.got = b""
        self.ended_at: float | None = None
        self._goes = asyncio.Event()
        self._goes.set()
        self._task = asyncio.create_task(self._read())

    async def _read(self) -> None:
        async for piece in self.listener.sound():
            self.got += piece
            await self._goes.wait()
        self.ended_at = clock()

    def freeze(self) -> None:
        """Takes nothing any more, and says nothing about it."""
        self._goes.clear()

    def thaw(self) -> None:
        self._goes.set()

    async def leave(self) -> None:
        self._task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await self._task
        self.listener.leave()

    @property
    def first(self) -> int:
        return number(self.got)

    @property
    def seconds(self) -> float:
        return len(self.got) / MP3_BYTES * MP3_SECONDS


def number(sound: bytes) -> int:
    """Of the frame that it begins with."""
    assert sound[:2] == b"\xff\xfb", "it begins inside a frame"
    return int.from_bytes(sound[8:12])


@asynccontextmanager
async def playing(station: Station) -> AsyncIterator[Hub]:
    hub = Hub(station.open)
    try:
        yield hub
    finally:
        await hub.stop()


Test = Callable[[Station, Hub], Coroutine[Any, Any, None]]


def with_station(test: Test, station: Station | None = None) -> None:
    async def main() -> None:
        made = station or Station()
        async with playing(made) as hub:
            await test(made, hub)

    run(main())


async def join(hub: Hub, n: int = 1, *args: Any, station_id: int = 1, **more: Any) -> Browser:
    return Browser(await hub.join(ROW if station_id == 1 else row(station_id), n, *args, **more))


async def refused(joining: Coroutine[Any, Any, Any]) -> str:
    with pytest.raises(CannotPlay) as caught:
        await joining
    return caught.value.problem


# Joining


def test_who_joins_gets_what_is_kept_up_to_a_minute() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(251)  # 6 seconds
        first = await join(hub, 1)
        await asyncio.sleep(1)
        assert first.got == mp3(250)
        await station.live(90, first=251)
        second = await join(hub, 2)
        await asyncio.sleep(1)
        assert second.seconds == pytest.approx(60, abs=0.1)
        assert first.got.endswith(second.got)
        assert first.got == mp3(len(first.got) // MP3_BYTES)
        assert len(station.connections) == 1

    with_station(test)


def test_two_who_join_in_the_same_moment_get_one_connection() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.takes = 2
        station.first = mp3(10)
        browsers = await asyncio.gather(*(join(hub, n) for n in range(5)))
        await asyncio.sleep(1)
        assert [browser.got for browser in browsers] == [mp3(9)] * 5
        assert len(station.tried) == 1

    with_station(test)


@pytest.mark.parametrize(
    ("reason", "problem"),
    [
        ("no_answer", "no_answer"),
        ("not_allowed", "no_answer"),
        ("not_a_stream", "not_a_stream"),
        ("hls", "not_a_stream"),
    ],
)
def test_a_station_that_cannot_be_joined(reason: Reason, problem: str) -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.refuses = reason
        assert await refused(join(hub)) == problem
        assert len(station.tried) == 1
        assert hub.now(1, 1, 0) == (None, problem)
        # While the browser tries again, it still says why.
        station.refuses, station.takes, station.first = None, 5, mp3(10)
        again = asyncio.create_task(join(hub, 2))
        await asyncio.sleep(1)
        assert hub.now(1, 2, 0) == (None, problem)
        await again
        assert hub.now(1, 2, 0) == (None, None)

    with_station(test)


def test_a_station_that_sends_no_frames() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = bytes(70_000)
        assert await refused(join(hub)) == "not_a_stream"
        assert station.open_now == 0

    with_station(test)


def test_64_kb_without_a_frame_end_a_station_that_played() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(101)
        browser = await join(hub)
        station.send(bytes(70_000))
        await asyncio.sleep(1)
        assert browser.ended_at is not None
        assert hub.now(1, 1, 0) == (None, "not_a_stream")
        assert len(station.tried) == 1

    with_station(test)


# Going on


def test_a_stream_goes_on_at_the_byte_where_it_broke() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        whole = await join(hub, 1)
        broken = await join(hub, 2)
        frame = await station.live(20, first=126)
        await broken.leave()
        got = broken.got[: len(broken.got) - 1000]  # what reached the browser
        assert len(got) % MP3_BYTES
        await station.live(30, first=frame)
        again = await join(hub, 2, len(got))
        await asyncio.sleep(1)
        assert got + again.got == whole.got
        # And again, by the same count of bytes
        twice = await join(hub, 2, 777)
        await asyncio.sleep(1)
        assert twice.got == whole.got[777:]

    with_station(test)


def test_the_same_stream_from_its_start_is_the_same() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        one = await join(hub, 1)
        await station.live(80, first=126)
        two = await join(hub, 1)
        await asyncio.sleep(1)
        assert two.got == one.got
        assert two.first == 0

    with_station(test)


@pytest.mark.parametrize("known", [True, False])
def test_a_byte_that_is_gone_or_unknown_is_the_live_program(known: bool) -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        stays = await join(hub, 1)
        leaves = await join(hub, 2)
        await leaves.leave()
        frame = await station.live(200, first=126)
        byte = 1000 if known else 5_000_000
        again = await join(hub, 2 if known else 3, byte)
        await asyncio.sleep(1)
        assert again.seconds == pytest.approx(60, abs=0.1)
        assert stays.got.endswith(again.got)
        assert again.first > 0
        # From there on the stream has its place again.
        await again.leave()
        await station.live(10, first=frame)
        third = await join(hub, 2 if known else 3, byte + 501)
        await asyncio.sleep(1)
        assert third.got.startswith(again.got[501:])

    with_station(test)


def test_another_join_goes_on_where_the_last_one_was_heard() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        first = await join(hub, 1)
        await join(hub, 9)  # so that the station goes on
        await first.leave()
        frame = await station.live(100, first=126)
        second = await join(hub, 2, heard=(1, 50_010))
        await asyncio.sleep(1)
        assert second.first == int(50.01 / MP3_SECONDS)
        await station.live(10, first=frame)
        # Its own time begins at 0 there.
        third = await join(hub, 3, heard=(2, 24_012))
        await asyncio.sleep(1)
        assert third.first == second.first + 1000

    with_station(test)


def test_what_was_heard_to_the_end_goes_on_with_what_comes() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        await join(hub, 1)
        # A browser counts a little more than the frames hold.
        second = await join(hub, 2, heard=(1, 3_050))
        await asyncio.sleep(1)
        assert second.got == b""
        station.send(mp3(10, 126))
        await asyncio.sleep(1)
        assert second.first == 125

    with_station(test)


@pytest.mark.parametrize("heard", [(1, 10_000), (1, 500_000), (99, 150_000)])
def test_a_moment_that_is_gone_or_unknown_is_a_first_join(heard: tuple[int, int]) -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        await join(hub, 1)
        await station.live(200, first=126)
        again = await join(hub, 2, heard=heard)
        await asyncio.sleep(1)
        assert again.seconds == pytest.approx(60, abs=0.1)

    with_station(test)


def test_a_place_in_a_station_that_was_closed_means_nothing() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(500)
        first = await join(hub, 1)
        await first.leave()
        await asyncio.sleep(31)
        assert station.open_now == 0
        station.first = mp3(500, 9000)
        for again in (await join(hub, 1, 1000), await join(hub, 2, heard=(1, 5000))):
            await asyncio.sleep(1)
            assert again.first == 9000

    with_station(test)


def test_streams_are_forgotten_and_one_that_plays_is_not() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(500)
        plays = await join(hub, 1)
        await asyncio.sleep(1)
        await plays.leave()
        for n in range(10, 10 + 2 * MOST_STREAMS):
            (await hub.join(ROW, n)).leave()
            hub.now(1, 1, 0)
        assert len(hub._streams) == MOST_STREAMS
        again = await join(hub, 1, 1000)
        gone = await join(hub, 10, 1000)
        await asyncio.sleep(1)
        assert again.got == plays.got[1000:]
        assert gone.first == 0

    with_station(test)


# Falling behind


def test_who_takes_nothing_is_let_go_after_two_minutes_and_does_not_count() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        dead = await join(hub, 1)
        await asyncio.sleep(1)
        dead.freeze()
        frame = await station.live(115, first=126)
        assert dead.listener in hub._stations[1].listeners
        frame = await station.live(10, first=frame)
        assert not hub._stations[1].listeners
        await station.live(31, first=frame)
        assert station.open_now == 0  # though nobody has closed the connection
        assert dead.ended_at is None
        dead.thaw()
        await asyncio.sleep(1)
        assert dead.ended_at is not None  # an end, and not an error

    with_station(test)


def test_who_is_behind_is_not_moved_while_its_place_is_kept() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        slow = await join(hub, 1)
        await asyncio.sleep(1)
        slow.freeze()
        frame = await station.live(110, first=126)
        slow.thaw()
        frame = await station.live(100, first=frame)
        assert slow.got == mp3(frame - 1)
        assert slow.ended_at is None

    with_station(test)


# The connection to the station


def test_the_station_is_closed_half_a_minute_after_the_last_one_left() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        one, two = await join(hub, 1), await join(hub, 2)
        await one.leave()
        await asyncio.sleep(100)
        assert station.open_now == 1
        await two.leave()
        await asyncio.sleep(29)
        three = await join(hub, 3)
        await asyncio.sleep(100)
        assert station.open_now == 1
        await three.leave()
        await asyncio.sleep(29.9)
        assert station.open_now == 1
        await asyncio.sleep(0.2)
        assert station.open_now == 0
        assert len(station.tried) == 1

    # The station says nothing for so long, which only the fetcher minds.
    with_station(test)


def test_the_last_one_leaves_while_the_station_is_being_joined() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.takes = 1000
        joining = asyncio.create_task(join(hub))
        await asyncio.sleep(1)
        joining.cancel()
        await asyncio.sleep(31)
        assert not hub._stations
        assert not hub._tasks

    with_station(test)


def test_a_station_that_breaks_off_is_joined_again() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(1001)
        browser = await join(hub)
        await asyncio.sleep(20)
        station.refuses = "no_answer"
        broke = clock()
        station.end()
        await asyncio.sleep(35)
        assert [round(at - broke) for at in station.tried[1:]] == [1, 3, 7, 15, 30]
        assert hub.now(1, 1, 0) == (None, "no_answer")
        station.refuses = None
        station.first = mp3(500, 5000)
        await asyncio.sleep(15)
        # The listener kept its connection, and the new sound follows the old.
        assert browser.ended_at is None
        assert browser.got == mp3(1000) + mp3(499, 5000)
        assert hub.now(1, 1, 0) == (None, None)
        # Time counts by the frames.
        after = await join(hub, 2, heard=(1, 24_012))
        await asyncio.sleep(1)
        assert after.first == 5000

    with_station(test)


def test_a_minute_without_an_answer_ends_it() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(101)
        browser = await join(hub)
        await asyncio.sleep(20)
        station.refuses, station.takes = "no_answer", 7
        broke = clock()
        station.end()
        await asyncio.sleep(59)
        assert browser.ended_at is None
        await asyncio.sleep(2)
        assert browser.ended_at == pytest.approx(broke + 60)
        assert hub.now(1, 1, 0) == (None, "no_answer")
        assert not hub._stations

    with_station(test)


def test_a_station_that_breaks_off_again_and_again_is_asked_less_often() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(101)
        browser = await join(hub)
        for _ in range(200):
            station.end()
            await asyncio.sleep(1)
        assert 14 <= len(station.tried) <= 20
        assert browser.ended_at is None

    with_station(test)


def test_a_station_that_comes_back_as_something_else_is_let_go() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(101)
        browser = await join(hub)
        station.kind, station.first = "aac", adts(300) * 10
        station.end()
        await asyncio.sleep(5)
        assert browser.got == mp3(100)
        assert browser.ended_at is not None
        again = await join(hub, 2)
        assert again.listener.coding == "aac"

    with_station(test)


def test_bytes_without_frames_are_silence() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(101)
        await join(hub)
        for _ in range(27):
            station.send(b"\0")
            await asyncio.sleep(1)
        assert len(station.tried) == 2

    with_station(test)


def test_a_station_that_sends_too_fast_is_read_as_fast_as_it_plays() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(1)
        joining = asyncio.create_task(join(hub))
        await asyncio.sleep(0)
        for minute in range(10):
            for part in range(60):
                station_frame = (minute * 60 + part) * 42
                while not station.connections:
                    await asyncio.sleep(0)
                station.send(mp3(42, station_frame + 1))
        browser = await joining
        await asyncio.sleep(1)
        taken = station.connections[0].taken / MP3_BYTES * MP3_SECONDS
        assert 60 <= taken <= 64
        await asyncio.sleep(200)
        taken = station.connections[0].taken / MP3_BYTES * MP3_SECONDS
        assert 260 <= taken <= 264
        assert browser.ended_at is None

    with_station(test)


# Four stations


def test_a_fifth_station_is_refused_and_the_four_go_on() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        four = [await join(hub, n, station_id=n) for n in range(1, 5)]
        assert await refused(join(hub, 5, station_id=5)) == "too_many"
        assert hub.now(5, 5, 0) == (None, "too_many")
        assert station.open_now == 4
        for connection in station.connections:
            connection.sent.put_nowait(mp3(10, 126))
        await asyncio.sleep(1)
        assert [browser.got for browser in four] == [mp3(135)] * 4
        # A second listener of one of the four is welcome.
        await join(hub, 6, station_id=4)

    with_station(test)


def test_a_station_without_listeners_makes_way() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        # Someone goes through the stations.
        for n in range(1, 10):
            browser = await join(hub, n, station_id=n)
            await asyncio.sleep(1)
            await browser.leave()
            assert station.open_now <= 4
        assert sorted(hub._stations) == [6, 7, 8, 9]
        assert hub.now(1, 1, 0) == (None, None)

    with_station(test)


def test_a_place_that_is_free_in_a_moment_is_waited_for() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        four = [await join(hub, n, station_id=n) for n in range(1, 5)]
        fifth = asyncio.create_task(join(hub, 5, station_id=5))
        await asyncio.sleep(0.5)
        await four[0].leave()
        await fifth
        assert sorted(hub._stations) == [2, 3, 4, 5]

    with_station(test)


# Names


def test_a_name_belongs_to_a_moment() -> None:
    async def test(station: Station, hub: Hub) -> None:
        names = [b"StreamTitle='First';", *[b""] * 9, b"StreamTitle='Second';"]
        station.first = with_names(mp3(2001), 100 * MP3_BYTES, *names)
        await join(hub, 1)
        await asyncio.sleep(1)
        assert hub.now(1, None, None) == ("Second", None)
        assert hub.now(1, 1, None) == ("Second", None)
        assert hub.now(1, 1, 0) == ("First", None)  # it played before the station said so
        assert hub.now(1, 1, 25_000) == ("First", None)
        assert hub.now(1, 1, 27_000) == ("Second", None)
        assert hub.now(1, 99, 0) == ("Second", None)
        await join(hub, 2, heard=(1, 20_000))
        assert hub.now(1, 2, 5_000) == ("First", None)
        assert hub.now(1, 2, 7_000) == ("Second", None)

    with_station(test, Station(metaint=100 * MP3_BYTES))


def test_a_flood_of_names_is_bounded() -> None:
    async def test(station: Station, hub: Hub) -> None:
        names = [f"StreamTitle='{n}';".encode() for n in range(3000)]
        station.first = with_names(mp3(2001), 256, *names)
        await join(hub, 1)
        await asyncio.sleep(1)
        assert hub.now(1, None, None) == ("2999", None)
        assert len(hub._stations[1]._names) <= hub_module.MOST_NAMES

    with_station(test, Station(metaint=256))


def test_a_stream_that_skipped_still_knows_its_names() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        first = await join(hub, 1)
        await join(hub, 9)
        await first.leave()
        await station.live(200, first=126)
        again = await join(hub, 1, 1000)
        await asyncio.sleep(1)
        # The clock of the browser stood at 62 ms when it got there.
        third = await join(hub, 2, heard=(1, 62 + 24_000))
        await asyncio.sleep(1)
        assert third.first - again.first == pytest.approx(1000, abs=2)

    with_station(test)


# The end


def test_a_stop_ends_everything() -> None:
    async def test(station: Station, hub: Hub) -> None:
        station.first = mp3(126)
        browser = await join(hub, 1)
        station.takes = 1000
        joining = asyncio.create_task(refused(join(hub, 2, station_id=2)))
        await asyncio.sleep(1)
        before = clock()
        await hub.stop()
        assert clock() == before
        assert station.open_now == 0
        assert not hub._tasks
        await asyncio.sleep(1)
        assert browser.ended_at is not None
        assert await joining == "no_answer"
        assert await refused(join(hub, 3)) == "no_answer"
        hub.start()
        station.takes = 0
        await join(hub, 4)

    with_station(test)


def test_an_error_says_nothing_of_the_station(caplog: pytest.LogCaptureFixture) -> None:
    async def broken(address: str) -> Any:
        raise RuntimeError(address)

    async def main() -> None:
        assert await refused(join(Hub(broken))) == "no_answer"

    with caplog.at_level(logging.DEBUG):
        run(main())
    assert "RuntimeError" in caplog.text
    assert "example" not in caplog.text.lower()
