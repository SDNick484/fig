"""GET /api/moodbar/{trackId}.

No profile is asked for: moodbars are the same for everyone.
"""

import hashlib
from typing import Annotated

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response
from fastapi.responses import JSONResponse

from fig.api.deps import get_db
from fig.db import Database
from fig.errors import ApiError
from fig.jobs.queue import JobQueue
from fig.moodbar import store

router = APIRouter()

RETRY_SECONDS = 3
CURRENT_PRIORITY = 100
NEXT_PRIORITY = 50


def _matches(if_none_match: str, etag: str) -> bool:
    tags = [tag.strip().removeprefix("W/") for tag in if_none_match.split(",")]
    return etag in tags or "*" in tags


def _none() -> ApiError:
    return ApiError(404, "no_moodbar", "No moodbar")


@router.get("/api/moodbar/{track_id}")
def moodbar(
    track_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    request: Request,
    db: Annotated[Database, Depends(get_db)],
    next_track: Annotated[bool, Query(alias="next")] = False,
    if_none_match: Annotated[str | None, Header()] = None,
) -> Response:
    """The bytes, or 202 while they are being built."""
    stored = store.look_up(db, track_id)
    if stored is None:
        raise ApiError(404, "unknown_track", "No such track")
    if stored.data is not None:
        if not stored.data:  # too short to have one
            raise _none()
        etag = f'"{hashlib.sha256(stored.data).hexdigest()[:32]}"'
        # "no-cache" makes the browser ask each time, so a changed file shows at once.
        headers = {"ETag": etag, "Cache-Control": "private, no-cache"}
        if if_none_match is not None and _matches(if_none_match, etag):
            return Response(status_code=304, headers=headers)
        return Response(stored.data, media_type="application/octet-stream", headers=headers)
    if stored.missing:
        raise _none()

    jobs: JobQueue = request.app.state.jobs
    priority = NEXT_PRIORITY if next_track else CURRENT_PRIORITY
    job = jobs.get(store.KIND, str(track_id))
    # Adding a failed job would start it afresh, so only a changed file may do that.
    if job is not None and job.state == "failed" and stored.tried:
        raise _none()
    # Adding a running job would run it once more, so only raise a waiting one.
    if job is None or job.state == "failed" or (job.state == "queued" and job.priority < priority):
        jobs.add(store.KIND, str(track_id), priority)
    headers = {"Retry-After": str(RETRY_SECONDS), "Cache-Control": "no-store"}
    return JSONResponse({"status": "pending"}, status_code=202, headers=headers)
