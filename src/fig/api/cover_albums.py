"""The albums and their covers, and choosing a cover for one.

No profile is asked for: covers are the same for everyone, and anyone may change one.
"""

from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Request
from fastapi.concurrency import run_in_threadpool

from fig.api.deps import get_db, read_body
from fig.api.models import ApiModel
from fig.covers.albums import CoverAlbum, cover_albums
from fig.covers.chosen import UnknownTrack, choose_cover, forget_cover
from fig.covers.store import MOST_BYTES, BadImage, CoverStore
from fig.db import Database
from fig.errors import ApiError
from fig.locks import Busy

router = APIRouter()

TrackId = Annotated[int, Path(ge=1, le=2**63 - 1)]
Db = Annotated[Database, Depends(get_db)]


class CoverAlbums(ApiModel):
    checking: bool
    albums: list[CoverAlbum]


class ChosenCover(ApiModel):
    hash: str


class AutomaticCover(ApiModel):
    hash: str | None


def _store(request: Request) -> CoverStore:
    settings = request.app.state.settings
    return CoverStore(settings.data_dir / "covers", settings.music_dir)


def _no_track() -> ApiError:
    return ApiError(404, "not_found", "There is no such track")


@router.get("/api/cover-albums")
def list_albums(db: Db, missing: bool = False, filter: str = "") -> CoverAlbums:
    with db.read() as conn:
        checking, albums = cover_albums(conn, missing, filter)
    return CoverAlbums(checking=checking, albums=albums)


def _choose(db: Database, store: CoverStore, track_id: int, data: bytes) -> ChosenCover:
    try:
        with closing(db.connect()) as conn:
            return ChosenCover(hash=choose_cover(conn, store, track_id, data))
    except UnknownTrack:
        raise _no_track() from None
    except BadImage as error:
        raise ApiError(400, "bad_image", f"The image cannot be used: {error}") from error
    except Busy:
        raise ApiError(503, "busy", "fig is busy with other images. Try again") from None


@router.put("/api/albums/{track_id}/cover")
async def upload_cover(track_id: TrackId, request: Request, db: Db) -> ChosenCover:
    """The body is the image itself."""
    data = await read_body(request, MOST_BYTES, "The image")
    return await run_in_threadpool(_choose, db, _store(request), track_id, data)


@router.delete("/api/albums/{track_id}/cover")
def back_to_automatic(track_id: TrackId, request: Request, db: Db) -> AutomaticCover:
    try:
        with closing(db.connect()) as conn:
            return AutomaticCover(hash=forget_cover(conn, _store(request), track_id))
    except UnknownTrack:
        raise _no_track() from None
