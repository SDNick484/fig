"""GET /api/radio/search: stations of the directory, by name.

Neither an answer, nor an error, nor a log line holds a station's address or the words
that were searched for. uvicorn's log of requests leaves radio out (see radio_stream.py).
"""

from functools import partial
from typing import Annotated

from anyio import from_thread
from fastapi import APIRouter, Depends, Request

from fig.api.deps import get_db
from fig.api.models import ApiModel
from fig.api.radio import directory_unreachable, require_radio
from fig.db import Database
from fig.errors import ApiError
from fig.radio import stations
from fig.radio.directory import Directory, Unanswered
from fig.radio.fetch import Kind

MOST_WORDS = 100  # characters

router = APIRouter(dependencies=[Depends(require_radio)])

Db = Annotated[Database, Depends(get_db)]


class Found(ApiModel):
    """Never the address."""

    directory_id: str
    name: str
    kind: Kind
    bitrate: int | None  # kbps
    country: str
    station_id: int | None  # in the list already


class Results(ApiModel):
    results: list[Found]


class _Dropped(BaseException):
    """Nobody waits for this search any more. Not an Exception: see ProviderService."""


@router.get("/api/radio/search")
def search_directory(request: Request, db: Db, q: str = "") -> Results:
    words = stations.clean(q) if len(q) <= MOST_WORDS else None
    if not words:
        raise ApiError(400, "bad_request", f"Search with 1 to {MOST_WORDS} characters")

    def dropped() -> None:
        # The page ends the request of a search that another one has overtaken.
        if from_thread.run(request.is_disconnected):
            raise _Dropped

    # Patient: it takes no turn before its time, so a dropped search takes none.
    client = partial(request.app.state.providers.http, patient=True, check=dropped)
    directory: Directory = request.app.state.radio_directory
    try:
        entries = directory.search(client, words)
    except Unanswered:
        raise directory_unreachable() from None
    except _Dropped:
        return Results(results=[])  # which nobody gets
    with db.read() as conn:
        known = {station.address: station.id for station in stations.list_all(conn)}
    return Results(
        results=[
            Found(
                directory_id=entry.id,
                name=entry.name,
                kind=entry.kind,
                bitrate=entry.bitrate,
                country=entry.country,
                station_id=next((known[a] for a in entry.addresses if a in known), None),
            )
            for entry in entries
        ]
    )
