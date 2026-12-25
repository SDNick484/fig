"""/api/similar: songs that go with the songs of a playlist, and the switch for similar artists.

Nothing here makes a request to another service or waits for one. The job worker does.
"""

import time
from typing import Annotated, Literal

from fastapi import APIRouter, BackgroundTasks, Depends, Request
from pydantic import Field, StrictBool, StrictInt

from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel
from fig.config import Settings
from fig.db import Database
from fig.errors import ApiError
from fig.similar import artists, job, score
from fig.similar.load import LibraryCache, load_listener

MOST_PICKS = 50
MOST_SEEDS = 500  # as in the browser
MOST_LISTED = 1000  # KEEP_RECENT in the browser

router = APIRouter()

Listed = Annotated[list[StrictInt], Field(max_length=MOST_LISTED)]
Db = Annotated[Database, Depends(get_db)]
ArtistState = Literal["on", "looking", "off", "disabled"]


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
    artists: ArtistState  # the state of the similar artists


class SettingsChange(ApiModel):
    similar_artists: StrictBool


class SettingsModel(ApiModel):
    similar_artists: bool
    disabled: bool  # providers are turned off on this server, so the switch does nothing


# No profile is asked for: the switch holds for the whole house, and anyone may change it.


@router.get("/api/similar/settings")
def read_settings(request: Request, db: Db) -> SettingsModel:
    settings: Settings = request.app.state.settings
    with db.read() as conn:
        on = artists.switched_on(conn)
    return SettingsModel(similar_artists=on, disabled=not settings.providers_enabled)


@router.put("/api/similar/settings")
def change_settings(change: SettingsChange, request: Request, db: Db) -> SettingsModel:
    with db.write() as conn:
        artists.switch(conn, change.similar_artists)
    return read_settings(request, db)


def _reason(reason: score.Reason) -> NamedReason | PlainReason:
    if reason.kind in ("years", "playlist", "sitting"):
        return PlainReason(kind=reason.kind)
    return NamedReason(kind=reason.kind, name=reason.name or "")


# Not async: the work takes a moment, and is done in a thread beside the event loop.
@router.post("/api/similar/next")
def next_similar(
    wanted: Wanted,
    request: Request,
    after: BackgroundTasks,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Db,
) -> Picks:
    """More songs from the library for a playlist, once or endlessly."""
    cache: LibraryCache = request.app.state.similar_library
    settings: Settings = request.app.state.settings
    state: ArtistState = "off" if settings.providers_enabled else "disabled"
    related: score.Related = {}
    with db.read() as conn:
        library = cache.get(conn)
        if not len(library.positions(wanted.seeds)):
            raise ApiError(400, "no_seeds", "None of the starting songs is in the library")
        listener = load_listener(conn, library, profile_id)
        if settings.providers_enabled and artists.switched_on(conn):
            known = artists.known(conn, library.artists_of(wanted.seeds))
            related = known.related
            looking, new_jobs = job.waiting(conn, known.lacking)
            state = "looking" if looking else "on"
            if new_jobs:
                # After the answer, which must not wait for a scan that holds the database.
                after.add_task(request.app.state.jobs.add_new, job.KIND, new_jobs, job.PRIORITY)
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
        related=related,
        now=int(time.time()),
        seed=None,
    )
    return Picks(
        track_ids=[pick.track_id for pick in picks],
        reasons={pick.track_id: [_reason(one) for one in pick.reasons] for pick in picks},
        artists=state,
    )
