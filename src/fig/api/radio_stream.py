"""/api/radio/stations/{id}/stream and .../now: listen to a station.

The answers are what phones and Chrome were seen to need: see docs/radio-lab.md. A stream has no
length and status 200, and one that goes on in the middle has 206.
"""

import asyncio
import logging
import re
from typing import Annotated

import anyio
from fastapi import APIRouter, Depends, Query, Request
from starlette.responses import Response
from starlette.types import Receive, Scope, Send

from fig.api.deps import get_db
from fig.api.models import ApiModel
from fig.api.radio import require_radio
from fig.db import Database
from fig.errors import ApiError, error_response
from fig.radio import stations
from fig.radio.hub import MOST_STATIONS, CannotPlay, Hub, Problem

router = APIRouter(dependencies=[Depends(require_radio)])

Db = Annotated[Database, Depends(get_db)]
StreamNumber = Annotated[int, Query(ge=0, lt=2**48)]
Milliseconds = Annotated[int, Query(ge=0, lt=2**48)]

_TYPES = {"mp3": "audio/mpeg", "aac": "audio/aac"}
_REFUSALS: dict[Problem, tuple[int, str]] = {
    "no_answer": (502, "The station does not answer"),
    "not_a_stream": (502, "The station sends nothing that fig can play"),
    "too_many": (503, f"{MOST_STATIONS} other stations are playing, which is the most at a time"),
}
# An answer to a range has to name a last byte, and a station has none.
LAST_BYTE = 100_000_000_000 - 1
_RANGE = re.compile(r"bytes=([0-9]{1,15})-([0-9]{0,15})")


def _not_radio(record: logging.LogRecord) -> bool:
    return "/api/radio/" not in record.getMessage()


# uvicorn's log of requests would tell who listens to which station, and when.
logging.getLogger("uvicorn.access").addFilter(_not_radio)


class Now(ApiModel):
    title: str | None
    problem: Problem | None


def _range(header: str | None) -> tuple[int, int | None]:
    """The first byte, and the last one if the range has an end. The start of the stream for
    everything else: it has no last bytes, and no parts to put together."""
    match = _RANGE.fullmatch((header or "").replace(" ", ""))
    if match is None:
        return 0, None
    first, last = int(match[1]), int(match[2]) if match[2] else None
    # A question for the first bytes, as Safari asks it, gets all of them like any other.
    if first == 0 or (last is not None and last < first):
        return 0, None
    return first, last


class RadioResponse(Response):
    """Joins the station, and sends its sound until one of the two is gone.

    It joins only here, and not in the route, because only an answer can notice that the browser
    went away. Someone who goes through the stations must not hold a place at each.
    """

    def __init__(
        self,
        hub: Hub,
        station: stations.StationRow,
        n: int,
        wanted: tuple[int, int | None],
        heard: tuple[int, int] | None,
    ) -> None:
        super().__init__(headers={"Cache-Control": "no-store"})
        del self.headers["Content-Length"]
        self._hub = hub
        self._station = station
        self._n = n
        self._first, self._last = wanted
        self._heard = heard

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        error: Exception | None = None
        async with anyio.create_task_group() as group:

            async def stop_when_gone() -> None:
                while (await receive())["type"] != "http.disconnect":
                    pass
                group.cancel_scope.cancel()

            group.start_soon(stop_when_gone)
            try:
                await self._answer(scope, receive, send)
            except Exception as problem:  # the group would wrap it
                error = problem
            group.cancel_scope.cancel()
        if error is not None:
            raise error

    async def _answer(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            listener = await self._hub.join(self._station, self._n, self._first, self._heard)
        except CannotPlay as refusal:
            status, message = _REFUSALS[refusal.problem]
            answer = error_response(status, refusal.problem, message, {"Cache-Control": "no-store"})
            await answer(scope, receive, send)
            return
        left = None
        self.headers["Content-Type"] = _TYPES[listener.coding]
        if self._first:
            last = max(LAST_BYTE, self._first) if self._last is None else self._last
            self.status_code = 206
            self.headers["Content-Range"] = f"bytes {self._first}-{last}/*"
            if self._last is not None:
                left = self._last - self._first + 1
        try:
            await send(
                {
                    "type": "http.response.start",
                    "status": self.status_code,
                    "headers": self.raw_headers,
                }
            )
            async for piece in listener.sound():
                if left is not None:
                    piece = piece[:left]
                    left -= len(piece)
                await send({"type": "http.response.body", "body": piece, "more_body": True})
                if left == 0:
                    break
            # Also for a listener that is dropped. After an answer that breaks off, Chrome asks
            # for the rest by itself, and a station that someone paused would never be closed.
            await send({"type": "http.response.body", "body": b"", "more_body": False})
        finally:
            listener.leave()


async def _find(db: Database, station_id: int) -> stations.StationRow:
    def look() -> stations.StationRow | None:
        with db.read() as conn:
            return stations.find(conn, station_id)

    station = await asyncio.to_thread(look)
    if station is None:
        raise ApiError(404, "not_found", "No such station")
    return station


# Both run in the event loop, as the hub does.


@router.get("/api/radio/stations/{station_id}/stream")
async def stream(
    station_id: int,
    request: Request,
    db: Db,
    n: StreamNumber,
    from_: Annotated[StreamNumber | None, Query(alias="from")] = None,
    at: Milliseconds | None = None,
) -> Response:
    """The sound, from the reserve on, or from where stream `from` was heard for `at` ms."""
    station = await _find(db, station_id)
    heard = None if from_ is None or at is None else (from_, at)
    hub: Hub = request.app.state.radio_hub
    return RadioResponse(hub, station, n, _range(request.headers.get("range")), heard)


@router.get("/api/radio/stations/{station_id}/now")
async def now(
    station_id: int,
    request: Request,
    response: Response,
    db: Db,
    n: StreamNumber | None = None,
    at: Milliseconds | None = None,
) -> Now:
    """The song's name, and why the station does not play. One that was removed goes on for
    those who listen to it."""
    hub: Hub = request.app.state.radio_hub
    if not hub.plays_now(station_id):
        await _find(db, station_id)
    title, problem = hub.now(station_id, n, at)
    response.headers["Cache-Control"] = "no-store"
    return Now(title=title, problem=problem)
