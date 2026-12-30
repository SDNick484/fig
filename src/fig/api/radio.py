"""/api/radio/stations: the house's radio stations.

No answer holds a station's address, and no error quotes what was sent.
"""

import asyncio
import contextlib
import json
from typing import Annotated, Any

import httpx
from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field, StrictInt

from fig.api.deps import get_db, read_body
from fig.api.models import ApiModel
from fig.db import Database
from fig.errors import ApiError
from fig.radio import stations
from fig.radio.fetch import Fetcher, Kind, Reason, Refused

MOST_TRIES = 2  # addresses that are tried at a time
_MOST_BODY = 2**20

_REFUSALS: dict[Reason, tuple[int, str]] = {
    "not_allowed": (400, "This address is not allowed"),
    "no_answer": (502, "The station does not answer"),
    "not_a_stream": (400, "This address is not a radio stream that fig can play"),
    "hls": (400, "This kind of station, HLS, does not work yet"),
}


def _is_on(request: Request) -> bool:
    on: bool = request.app.state.settings.providers_enabled
    return on


def require_radio(request: Request) -> None:
    """Radio reaches other services, so it is off when they are. For every radio router."""
    if not _is_on(request):
        raise ApiError(403, "radio_off", "Requests to other services are turned off on this server")


router = APIRouter()
# All but the list, which every page asks for at its start: a browser reports a refusal as an error.
_with_radio = APIRouter(dependencies=[Depends(require_radio)])

Db = Annotated[Database, Depends(get_db)]


class Station(ApiModel):
    """Never the address."""

    id: int
    name: str
    kind: Kind
    bitrate: int | None  # kbps


class StationList(ApiModel):
    stations: list[Station] | None  # None while radio is off


class Change(ApiModel):
    name: str | None = None
    position: Annotated[StrictInt, Field(ge=0)] | None = None


class NewStation(ApiModel):
    address: str
    name: str  # empty for the station's own


def _model(row: stations.StationRow) -> Station:
    return Station(id=row.id, name=row.name, kind=row.kind, bitrate=row.bitrate)


def _bad_name() -> ApiError:
    return ApiError(400, "bad_request", "A name has 1 to 255 characters")


async def read_new(request: Request) -> NewStation:
    """What is to be added.

    Read by hand. A failed validation by pydantic or FastAPI keeps what was sent in the
    exception, and shows it in the exception's text.
    """
    body = await read_body(request, _MOST_BODY, "The request")
    data: Any = None
    # The error for this is raised below, where it does not refer to the one that quotes the body.
    with contextlib.suppress(ValueError, RecursionError):
        data = json.loads(body)
    if isinstance(data, dict) and "directoryId" in data:
        raise ApiError(400, "bad_request", "Adding from the directory is not possible yet")
    address = data.get("address") if isinstance(data, dict) else None
    if not isinstance(address, str):
        raise ApiError(400, "bad_request", "The body must be an object with an address")
    name = data.get("name")
    if not isinstance(name, str | None):
        raise _bad_name()
    name = stations.clean(name or "")
    if name is None:
        raise _bad_name()
    return NewStation(address=address, name=name)


def _store(db: Database, name: str, address: str, kind: Kind, bitrate: int | None) -> Station:
    with db.write() as conn:
        return _model(stations.add(conn, name, address, kind, bitrate))


@router.get("/api/radio/stations")
def list_stations(request: Request, db: Db) -> StationList:
    if not _is_on(request):
        return StationList(stations=None)
    with db.read() as conn:
        rows = stations.list_all(conn)
    return StationList(stations=[_model(row) for row in rows])


@_with_radio.post("/api/radio/stations", status_code=201)
async def add_station(
    request: Request, db: Db, new: Annotated[NewStation, Depends(read_new)]
) -> Station:
    """Try the address, and store it if a station answers."""
    fetcher: Fetcher = request.app.state.radio_fetcher
    tries: asyncio.Semaphore = request.app.state.radio_tries
    if tries.locked():  # nothing is awaited between this and taking a place
        raise ApiError(429, "busy", "fig is trying other addresses. Try again in a moment")
    async with tries:  # given back however this ends
        try:
            async with await fetcher.open(new.address) as opened:
                pass  # it plays, which is all that is asked here
        except Refused as refused:
            status, message = _REFUSALS[refused.reason]
            raise ApiError(status, refused.reason, message) from None
    # The host of what was typed, not of what a playlist file named.
    name = new.name or opened.name or stations.clean(httpx.URL(new.address.strip()).host)
    return await asyncio.to_thread(
        _store, db, name or "Station", opened.stream, opened.kind, opened.bitrate
    )


@_with_radio.patch("/api/radio/stations/{station_id}")
def change_station(station_id: int, change: Change, db: Db) -> Station:
    name = None
    if change.name is not None:
        name = stations.clean(change.name)
        if not name:
            raise _bad_name()
    with db.write() as conn:
        return _model(stations.change(conn, station_id, name, change.position))


@_with_radio.delete("/api/radio/stations/{station_id}", status_code=204, response_class=Response)
def remove_station(station_id: int, db: Db) -> None:
    with db.write() as conn:
        stations.remove(conn, station_id)


@_with_radio.post("/api/radio/stations/{station_id}/restore")
def restore_station(station_id: int, db: Db) -> Station:
    with db.write() as conn:
        return _model(stations.restore(conn, station_id))


router.include_router(_with_radio)
