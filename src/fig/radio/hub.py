"""The stations that play now: one connection to each, for all who listen to it.

A station's sound is kept for two minutes, and every listener reads it from there at its own
pace. That bridges breaks on both sides. A listener that comes back goes on where it broke off,
and one whose station breaks off hears what is left, while the station is joined again.

Whether someone listens cannot be read from a connection, as that of a phone out of reach stays
open for many minutes. A listener counts until the next thing to send to it is no longer kept.

All of this runs in the event loop, and nothing here is safe to call from a thread. What is
listened to is not logged.
"""

import asyncio
import contextlib
import itertools
import logging
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import aclosing
from dataclasses import dataclass
from typing import Literal

from fig.radio.convert import convert
from fig.radio.fetch import Opened, Refused
from fig.radio.frames import Coding, Frame, Framer, Kept, NoFrames
from fig.radio.icy import Splitter, Title
from fig.radio.stations import StationRow

log = logging.getLogger(__name__)

MOST_STATIONS = 4
PLACE_SECONDS = 1.0  # to wait for a place, as a browser that changes stations takes a moment
RESERVE_SECONDS = 60.0  # of the kept sound, for who joins
UNHEARD_SECONDS = 30.0  # until a station without listeners is closed
REJOIN_SECONDS = (1.0, 2.0, 4.0, 8.0, 15.0)  # the waits before each try, and the last for the rest
GIVE_UP_SECONDS = 60.0
# After this much without a break, the waits start over. A station that breaks off again and
# again is asked ever less often.
STEADY_SECONDS = 10.0
SILENT_SECONDS = 20.0  # with bytes from the station, but no frame in them
# A station may send its first minute at once. One that goes on like that is read no faster than
# it plays, or its listeners would fall behind.
AHEAD_SECONDS = 60.0
# How far a browser may be past the end of the sound that it got, by its own count.
PAST_END_SECONDS = 1.0
MOST_STREAMS = 1000  # that are remembered, to go on with
MOST_NAMES = 200  # of one station, all within the kept sound
MOST_PROBLEMS = 200
PIECE = 16 * 1024

Problem = Literal["no_answer", "not_a_stream", "too_many"]
Open = Callable[[str], Awaitable[Opened]]


class CannotPlay(Exception):
    def __init__(self, problem: Problem) -> None:
        super().__init__(problem)
        self.problem: Problem = problem


@dataclass(frozen=True, slots=True)
class _Stream:
    """Where the bytes and the seconds of one browser's stream are in the sound of its station."""

    station: int  # its number, not its id: places mean nothing after it was closed
    first: int  # the byte of the stream from which on this holds
    bytes_before: int  # from a place in the stream to the one in the station
    seconds_before: float | None  # the same for times. None if nobody knows.


class Listener:
    """One connection of a browser."""

    def __init__(self, station: "_Station") -> None:
        self._station = station
        self.place: int | None = None  # of the next byte to send. None until there is sound.

    @property
    def coding(self) -> Coding:
        return self._station.coding

    async def sound(self) -> AsyncGenerator[bytes]:
        """What there is, and then what comes. Ends when the station does, or when this
        listener is too far behind."""
        station = self._station
        while self in station.listeners and self.place is not None:
            piece = station.kept.read(self.place, PIECE)
            if piece:
                self.place += len(piece)
                yield piece
                await asyncio.sleep(0)  # the reserve can go out without a pause
            elif station.ended:
                return
            else:
                await station.news.wait()

    def leave(self) -> None:
        """Does not count any more. Can be called again."""
        self._station.leave(self)


class _Station:
    def __init__(self, hub: "Hub", number: int, row: StationRow) -> None:
        self.id = row.id
        self.number = number
        self._address = row.address
        self._hub = hub
        self.kept = Kept()
        self.coding: Coding = "mp3"  # right once there is sound
        self.listeners: set[Listener] = set()
        self.unheard_since = 0.0
        self.sounded = asyncio.Event()  # there is sound, or there will be none
        self.news = asyncio.Event()  # a new one after each
        self.broken = False  # it broke off, and is not back
        self.ended = False
        self.problem: Problem | None = None  # why it ended
        self._names: list[tuple[float, str | None]] = []
        self._paid_until = 0.0  # when what it sent has played, for someone who hears it live
        self._closing: asyncio.TimerHandle | None = None
        self.task = asyncio.create_task(self._run())

    # Listeners

    def enter(self) -> Listener:
        listener = Listener(self)
        self.listeners.add(listener)
        if self._closing is not None:
            self._closing.cancel()
            self._closing = None
        return listener

    def leave(self, listener: Listener) -> None:
        if listener not in self.listeners:
            return
        self.listeners.remove(listener)
        self._tell()
        if not self.listeners and not self.ended:
            loop = asyncio.get_running_loop()
            self.unheard_since = loop.time()
            self._closing = loop.call_later(UNHEARD_SECONDS, self.close)

    def _tell(self) -> None:
        news, self.news = self.news, asyncio.Event()
        news.set()

    # Names

    def _name(self, title: Title) -> None:
        if self._names and self._names[-1][1] == title.text:
            return
        # The first one was there before: a station sends the name of what plays when it is joined.
        time = self.kept.end_time if self._names else 0.0
        if self._names and self._names[-1][0] == time:
            self._names.pop()
        self._names.append((time, title.text))
        del self._names[:-MOST_NAMES]

    def name_at(self, time: float | None) -> str | None:
        """The song's name at a time of the kept sound, or the latest."""
        if not self._names:
            return None
        if time is None:
            return self._names[-1][1]
        return self._names[self._name_index(time)][1]

    def _name_index(self, time: float) -> int:
        return max(bisect_right(self._names, time, key=lambda name: name[0]) - 1, 0)

    # The connection

    def close(self) -> None:
        self.task.cancel()
        self._end(None)

    def _end(self, problem: Problem | None) -> None:
        if self.ended:
            return
        self.ended = True
        self.problem = problem
        if self._closing is not None:
            self._closing.cancel()
        self._hub.forget(self)
        self.sounded.set()
        self._tell()
        # Its listeners hear what is left. One that is out of reach must not hold it for long.
        asyncio.get_running_loop().call_later(RESERVE_SECONDS, self._free)

    def _free(self) -> None:
        self.kept.clear()
        self._drop_late()

    async def _run(self) -> None:
        problem: Problem = "no_answer"
        try:
            problem = await self._play()
        except Refused as refused:
            if refused.reason in ("not_a_stream", "hls"):
                problem = "not_a_stream"
        except NoFrames:
            problem = "not_a_stream"
        except Exception as error:
            # Only its kind: the text could say what was listened to.
            log.error("a radio station ended with %s", type(error).__name__)
        finally:
            self._end(problem)

    async def _play(self) -> Problem:
        """Play until the station is gone for good, and say why. Raises Refused and NoFrames."""
        clock = asyncio.get_running_loop().time
        opened = await self._hub.open(self._address)
        tries = 0
        while True:
            began = clock()
            async with opened:
                if not await self._pass_on(opened):
                    return "no_answer"
            if not self.sounded.is_set():
                return "not_a_stream"
            if clock() - began >= STEADY_SECONDS:
                tries = 0
            if not self.broken:
                self.broken = True
                give_up = clock() + GIVE_UP_SECONDS
            again = None
            try:
                async with asyncio.timeout_at(give_up):
                    while again is None:
                        await asyncio.sleep(REJOIN_SECONDS[min(tries, len(REJOIN_SECONDS) - 1)])
                        tries += 1
                        # Whatever it is, also a page that says that they will be back soon.
                        with contextlib.suppress(Refused):
                            again = await self._hub.open(self._address)
            except TimeoutError:
                return "no_answer"
            opened = again

    async def _pass_on(self, opened: Opened) -> bool:
        """Keep the sound of one connection until it ends. False if it is another kind of sound
        than before, which the listeners cannot be given."""
        coding: Coding = "mp3" if opened.kind == "mp3" else "aac"
        if not self.sounded.is_set():
            self.coding = coding
        elif coding != self.coding:
            return False
        framer = Framer(coding)
        sound = self._without_names(opened)
        if opened.kind == "other":
            sound = convert(sound)
        clock = asyncio.get_running_loop().time
        last = clock()
        async with aclosing(sound):
            async for data in sound:
                frames = framer.take(data)
                now = clock()
                if frames:
                    self._add(frames)
                    self._paid_until = max(self._paid_until, now)
                    self._paid_until += sum(frame.seconds for frame in frames)
                    if self._paid_until - now > AHEAD_SECONDS:
                        await asyncio.sleep(self._paid_until - now - AHEAD_SECONDS)
                    last = clock()
                elif now - last > SILENT_SECONDS:
                    break
        return True

    async def _without_names(self, opened: Opened) -> AsyncGenerator[bytes]:
        splitter = Splitter(opened.metaint)
        async for chunk in opened.chunks():
            for part in splitter.split(chunk):
                if isinstance(part, Title):
                    self._name(part)
                else:
                    yield part

    def _add(self, frames: list[Frame]) -> None:
        self.kept.add(frames)
        del self._names[: self._name_index(self.kept.start_time)]
        self.broken = False
        if not self.sounded.is_set():
            self.sounded.set()
            self._hub.plays(self)
        self._drop_late()
        self._tell()

    def _drop_late(self) -> None:
        start = self.kept.start
        for listener in list(self.listeners):
            if listener.place is not None and listener.place < start:
                self.leave(listener)


class Hub:
    """`open` is the fetcher's. The hub can be used until stop(), and again after start()."""

    def __init__(self, open: Open) -> None:
        self.open = open
        self._stations: dict[int, _Station] = {}  # by id
        self._numbers = itertools.count()
        self._streams: OrderedDict[int, _Stream] = OrderedDict()  # by n, the last used at the end
        self._problems: OrderedDict[int, Problem] = OrderedDict()  # by id, the newest at the end
        self._tasks: set[asyncio.Task[None]] = set()
        self._stopped = False

    def start(self) -> None:
        self._stopped = False

    async def stop(self) -> None:
        """Close every station. Those who listen get the end of their stream."""
        self._stopped = True
        for station in list(self._stations.values()):
            station.close()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def join(
        self, row: StationRow, n: int, byte: int = 0, heard: tuple[int, int] | None = None
    ) -> Listener:
        """Listen to a station, from byte `byte` of the stream `n`. `heard` is another stream, and
        for how many milliseconds it was heard. Raises CannotPlay.

        The caller calls leave() on the result, however it ends.
        """
        station = await self._station(row)
        listener = station.enter()
        try:
            await station.sounded.wait()
            if station.ended:
                raise CannotPlay(station.problem or "no_answer")
            listener.place = self._begin(station, n, byte, heard)
        except BaseException:
            listener.leave()
            raise
        return listener

    async def _station(self, row: StationRow) -> _Station:
        clock = asyncio.get_running_loop().time
        until = clock() + PLACE_SECONDS
        while True:
            if self._stopped:
                raise CannotPlay("no_answer")
            # Nothing is awaited from here until the station is in the list, so two who join it
            # in the same moment get the same one.
            station = self._stations.get(row.id)
            if station is not None:
                return station
            if self._make_room():
                break
            if clock() >= until:
                raise CannotPlay("too_many")
            await asyncio.sleep(PLACE_SECONDS / 10)
        station = _Station(self, next(self._numbers), row)
        self._stations[row.id] = station
        self._tasks.add(station.task)
        station.task.add_done_callback(self._tasks.discard)
        return station

    def _make_room(self) -> bool:
        """Whether one more station can play. One that nobody listens to makes way."""
        if len(self._stations) < MOST_STATIONS:
            return True
        unheard = [station for station in self._stations.values() if not station.listeners]
        if not unheard:
            return False
        min(unheard, key=lambda station: station.unheard_since).close()
        return True

    # For the stations

    def plays(self, station: _Station) -> None:
        self._problems.pop(station.id, None)

    def forget(self, station: _Station) -> None:
        if self._stations.get(station.id) is station:
            del self._stations[station.id]
        if station.problem is not None:
            self._problems[station.id] = station.problem
            self._problems.move_to_end(station.id)
            if len(self._problems) > MOST_PROBLEMS:
                self._problems.popitem(last=False)

    # Streams

    def _find(self, n: int, station: _Station) -> _Stream | None:
        stream = self._streams.get(n)
        if stream is None or stream.station != station.number:
            return None
        self._streams.move_to_end(n)
        return stream

    def _begin(self, station: _Station, n: int, byte: int, heard: tuple[int, int] | None) -> int:
        """The place from which on a listener gets the sound. Remembers it for `n`."""
        kept = station.kept
        stream = self._find(n, station)
        if stream is not None and byte >= stream.first:
            place = stream.bytes_before + byte
            if kept.start <= place <= kept.end:
                return place
        begin = None
        if not byte and heard is not None:
            before = self._find(heard[0], station)
            if before is not None and before.seconds_before is not None:
                time = before.seconds_before + heard[1] / 1000
                if kept.start_time <= time <= kept.end_time + PAST_END_SECONDS:
                    begin = kept.frame_at(time)
        if begin is None:
            begin = kept.last(RESERVE_SECONDS)
        # What the browser's clock shows when it gets there
        shown: float | None = None if byte else 0.0
        if byte and stream is not None and stream.seconds_before is not None:
            place = stream.bytes_before + byte
            if stream.first <= byte and place < kept.start:
                shown = kept.time_at(place) - stream.seconds_before
        self._streams[n] = _Stream(
            station.number,
            byte,
            begin - byte,
            None if shown is None else kept.time_at(begin) - shown,
        )
        self._streams.move_to_end(n)
        if len(self._streams) > MOST_STREAMS:
            self._streams.popitem(last=False)
        return begin

    def now(
        self, station_id: int, n: int | None, at: int | None
    ) -> tuple[str | None, Problem | None]:
        """The song's name at `at` milliseconds of the stream `n`, or the latest, and why the
        station does not play."""
        station = self._stations.get(station_id)
        if station is None:
            heard = sum(1 for other in self._stations.values() if other.listeners)
            return None, "too_many" if heard >= MOST_STATIONS else self._problems.get(station_id)
        if not station.sounded.is_set():
            # Why it did not play the last time: a browser asks while it tries again.
            return None, self._problems.get(station_id)
        time = None
        if n is not None and at is not None:
            stream = self._find(n, station)
            if stream is not None and stream.seconds_before is not None:
                time = stream.seconds_before + at / 1000
        return station.name_at(time), "no_answer" if station.broken else None

    def plays_now(self, station_id: int) -> bool:
        return station_id in self._stations
