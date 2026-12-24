"""GET /api/covers/{trackId}, and /api/covers/by-hash/{hash} for one that is known.

No profile is asked for: an <img> cannot send the header.
"""

from contextlib import closing
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Request, Response

from fig.api.deps import get_db
from fig.covers.fetch_job import want_cover
from fig.covers.local import cover_for
from fig.covers.store import SIZES, CoverStore
from fig.db import Database
from fig.errors import ApiError, error_response

router = APIRouter()

_SIZES = {str(size): size for size in SIZES}


def _matches(if_none_match: str, etag: str) -> bool:
    tags = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
    return etag in tags or "*" in tags


def _pixels(size: str) -> int:
    pixels = _SIZES.get(size)
    if pixels is None:
        raise ApiError(400, "bad_size", "size must be 64, 300, or 1000")
    return pixels


def _store(request: Request) -> CoverStore:
    settings = request.app.state.settings
    return CoverStore(settings.data_dir / "covers", settings.music_dir)


def _no_cover() -> Response:
    return error_response(404, "no_cover", "No cover", {"Cache-Control": "no-store"})


def _image(
    store: CoverStore, hash: str, pixels: int, caching: str, if_none_match: str | None
) -> Response:
    etag = f'"{hash}-{pixels}"'
    headers = {"ETag": etag, "Cache-Control": caching}
    if if_none_match is not None and _matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    image = store.path(hash, pixels).read_bytes()
    return Response(image, media_type="image/jpeg", headers=headers)


@router.get("/api/covers/{track_id}")
def cover(
    track_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    size: str,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    pixels = _pixels(size)
    settings = request.app.state.settings
    store = _store(request)
    with closing(db.connect()) as conn:
        found = cover_for(conn, store, track_id)
        if found is None and settings.providers_enabled:
            want_cover(request.app.state.jobs, db, conn, track_id)  # the worker fetches it
    if found is None:
        return _no_cover()
    # Short, so that a cover chosen on another device is seen soon.
    return _image(store, found, pixels, "private, max-age=300", if_none_match)


@router.get("/api/covers/by-hash/{hash}")
def cover_by_hash(
    hash: Annotated[str, Path(pattern="^[0-9a-f]{64}$")],
    size: str,
    request: Request,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """A stored cover. Nothing is looked for, in the library or anywhere else."""
    pixels = _pixels(size)
    store = _store(request)
    if not store.restore(hash):
        return _no_cover()
    # A hash always names the same image.
    return _image(store, hash, pixels, "private, max-age=31536000, immutable", if_none_match)
