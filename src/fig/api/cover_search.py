"""Finding a cover: candidates for one album, and the lookup of all that lack one.

No profile is asked for, as with the other routes for covers.
"""

import logging
from typing import Annotated, Literal

from fastapi import APIRouter, Path, Query, Request, Response
from pydantic import Field

from fig.api.cover_albums import ChosenCover, Db, TrackId, _choose, _no_track, _store
from fig.api.models import ApiModel
from fig.covers.lookup_job import lookup_status, start_lookup, stop_lookup
from fig.covers.search import Candidate, CoverSearch, default_text
from fig.db import Database
from fig.errors import ApiError, error_response
from fig.providers.base import TrackQuery, track_query
from fig.providers.cover_art_archive import _artist

log = logging.getLogger(__name__)
router = APIRouter()

# It becomes part of an address, so nothing but a MusicBrainz ID will do.
MBID = "^[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}$"


class Candidates(ApiModel):
    status: Literal["ok", "later", "off"]
    query: str
    candidates: list[Candidate]


class Choice(ApiModel):
    id: str = Field(pattern=MBID)


class Lookup(ApiModel):
    running: bool
    done: int
    total: int
    found: int


def _search(request: Request) -> CoverSearch:
    search: CoverSearch = request.app.state.cover_search
    return search


def _providers_on(request: Request) -> bool:
    enabled: bool = request.app.state.settings.providers_enabled
    return enabled


def _off() -> ApiError:
    return ApiError(409, "providers_off", "Looking things up online is turned off on this server")


def _track(db: Database, track_id: int) -> TrackQuery:
    with db.read() as conn:
        track = track_query(conn, track_id)
    if track is None:
        raise _no_track()
    return track


@router.get("/api/albums/{track_id}/cover-candidates")
def cover_candidates(
    track_id: TrackId,
    request: Request,
    db: Db,
    q: Annotated[str, Query(max_length=1000)] = "",
) -> Candidates:
    track = _track(db, track_id)
    album, artist = track.album, _artist(track)
    text = q.strip() or default_text(album, artist)
    if not _providers_on(request):
        return Candidates(status="off", query=text, candidates=[])
    found = _search(request).search(text, album, artist)
    if found is None:
        return Candidates(status="later", query=text, candidates=[])
    return Candidates(status="ok", query=text, candidates=found)


@router.get("/api/cover-candidates/{id}")
async def candidate_image(id: Annotated[str, Path(pattern=MBID)], request: Request) -> Response:
    picture = None
    if _providers_on(request):
        try:
            picture = await _search(request).picture(id)
        except Exception as error:  # only the type: the text may hold the address
            log.warning("cover candidate: no image (%s)", type(error).__name__)
            return error_response(
                503, "unavailable", "The image cannot be had now", {"Cache-Control": "no-store"}
            )
    if picture is None:
        return error_response(404, "no_image", "No image", {"Cache-Control": "no-store"})
    return Response(
        picture.data,
        media_type=picture.media_type,
        headers={"Cache-Control": "private, max-age=86400"},
    )


@router.put("/api/albums/{track_id}/cover-candidate")
def choose_candidate(track_id: TrackId, choice: Choice, request: Request, db: Db) -> ChosenCover:
    _track(db, track_id)  # before anything is fetched for it
    if not _providers_on(request):
        raise _off()
    try:
        data = _search(request).large(choice.id)
    except Exception as error:
        log.warning("cover candidate: not fetched (%s)", type(error).__name__)
        raise ApiError(503, "unavailable", "The image cannot be had now. Try again") from None
    if data is None:
        raise ApiError(404, "no_image", "That release has no cover image")
    return _choose(db, _store(request), track_id, data)


def _lookup(db: Database) -> Lookup:
    return Lookup.model_validate(lookup_status(db), from_attributes=True)


@router.get("/api/cover-lookup")
def read_lookup(db: Db) -> Lookup:
    return _lookup(db)


@router.post("/api/cover-lookup")
def begin_lookup(request: Request, db: Db) -> Lookup:
    """Start one. If one is running, that is the answer."""
    if not _providers_on(request):
        raise _off()
    start_lookup(db, request.app.state.jobs)
    return _lookup(db)


@router.delete("/api/cover-lookup")
def end_lookup(db: Db) -> Lookup:
    stop_lookup(db)
    return _lookup(db)
