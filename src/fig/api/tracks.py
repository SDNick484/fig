"""GET /api/tracks."""

import re
from typing import Annotated

from fastapi import APIRouter, Depends

from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel, TrackModel
from fig.db import Database
from fig.errors import ApiError
from fig.tracks import track_models

router = APIRouter()

MOST_IDS = 500
# Comma-separated numbers, or nothing.
_IDS = re.compile(r"(?:[0-9]{1,18}(?:,[0-9]{1,18})*)?")


class TrackList(ApiModel):
    tracks: list[TrackModel]


@router.get("/api/tracks")
def tracks(
    ids: str,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> TrackList:
    if ids.count(",") >= MOST_IDS:
        raise ApiError(400, "too_many_ids", f"At most {MOST_IDS} ids at a time")
    if not _IDS.fullmatch(ids):
        raise ApiError(400, "bad_request", "ids must be numbers separated by commas")
    wanted = [int(part) for part in ids.split(",") if part]
    with db.read() as conn:
        return TrackList(tracks=track_models(conn, wanted, profile_id))
