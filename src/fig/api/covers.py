"""GET /api/covers/{trackId}.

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


@router.get("/api/covers/{track_id}")
def cover(
    track_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    size: str,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    pixels = _SIZES.get(size)
    if pixels is None:
        raise ApiError(400, "bad_size", "size must be 64, 300, or 1000")
    settings = request.app.state.settings
    store = CoverStore(settings.data_dir / "covers", settings.music_dir)
    with closing(db.connect()) as conn:
        found = cover_for(conn, store, track_id)
        if found is None and settings.providers_enabled:
            want_cover(request.app.state.jobs, db, conn, track_id)  # the worker fetches it
    if found is None:
        return error_response(404, "no_cover", "No cover", {"Cache-Control": "no-store"})
    etag = f'"{found}-{pixels}"'
    headers = {"ETag": etag, "Cache-Control": "private, max-age=86400"}
    if if_none_match is not None and _matches(if_none_match, etag):
        return Response(status_code=304, headers=headers)
    image = store.path(found, pixels).read_bytes()
    return Response(image, media_type="image/jpeg", headers=headers)
