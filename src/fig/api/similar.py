"""POST /api/similar/next: songs that go with the songs of a playlist."""

import time
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field, StrictInt

from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel
from fig.db import Database
from fig.errors import ApiError
from fig.similar import score
from fig.similar.load import LibraryCache, load_listener

MOST_PICKS = 50
MOST_SEEDS = 500  # as in the browser
MOST_LISTED = 1000  # KEEP_RECENT in the browser

router = APIRouter()

Listed = Annotated[list[StrictInt], Field(max_length=MOST_LISTED)]


class Wanted(ApiModel):
    count: Annotated[StrictInt, Field(ge=1, le=MOST_PICKS)]
    seeds: Annotated[list[StrictInt], Field(min_length=1, max_length=MOST_SEEDS)]
    upcoming: Listed  # the song playing and those after it
    recent: Listed  # oldest first
    skipped: Listed


class NamedReason(ApiModel):
    kind: Literal["similarArtist", "sameArtist", "genre"]
    name: str  # the starting artist, or the genre


class PlainReason(ApiModel):
    kind: Literal["years", "playlist", "sitting"]


class Picks(ApiModel):
    track_ids: list[int]
    reasons: dict[int, list[NamedReason | PlainReason]]  # by track id, the strongest first
    artists: Literal["on", "looking", "off", "disabled"]  # the state of the similar artists


def _reason(reason: score.Reason) -> NamedReason | PlainReason:
    if reason.kind in ("years", "playlist", "sitting"):
        return PlainReason(kind=reason.kind)
    return NamedReason(kind=reason.kind, name=reason.name or "")


# Not async: the work takes a moment, and is done in a thread beside the event loop.
@router.post("/api/similar/next")
def next_similar(
    wanted: Wanted,
    request: Request,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> Picks:
    """More songs from the library for a playlist, once or endlessly."""
    cache: LibraryCache = request.app.state.similar_library
    with db.read() as conn:
        library = cache.get(conn)
        if not len(library.positions(wanted.seeds)):
            raise ApiError(400, "no_seeds", "None of the starting songs is in the library")
        listener = load_listener(conn, library, profile_id)
    picks = score.pick(
        library,
        listener,
        score.Wanted(
            count=wanted.count,
            seeds=wanted.seeds,
            upcoming=wanted.upcoming,
            recent=wanted.recent,
            skipped=wanted.skipped,
        ),
        related={},  # similar artists are not looked up yet, so their state is "off"
        now=int(time.time()),
        seed=None,
    )
    return Picks(
        track_ids=[pick.track_id for pick in picks],
        reasons={pick.track_id: [_reason(one) for one in pick.reasons] for pick in picks},
        artists="off",
    )
