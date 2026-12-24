"""POST /api/events and PUT /api/tracks/{id}/rating."""

import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import Field

from fig.api.deps import get_db, parse_id, require_profile
from fig.api.models import ApiModel, PlayEventModel, TrackStatsModel
from fig.db import Database
from fig.errors import ApiError
from fig.listenbrainz.job import want_sending
from fig.stats.events import apply_events, set_rating
from fig.tracks import load_track_stats

router = APIRouter()

MOST_EVENTS = 200


class EventBatch(ApiModel):
    events: list[PlayEventModel] = Field(max_length=MOST_EVENTS)


class Accepted(ApiModel):
    accepted: list[str]


class Rating(ApiModel):
    rating: int | None = Field(strict=True, ge=0, le=10)


@router.post("/api/events")
def events(
    request: Request,
    batch: EventBatch,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> Accepted:
    with db.write() as conn:
        accepted = apply_events(conn, profile_id, batch.events, int(time.time()))
    if any(event.kind == "play" for event in batch.events):
        state = request.app.state
        want_sending(state.jobs, db, state.settings, profile_id)
    return Accepted(accepted=accepted)


@router.put("/api/tracks/{track_id}/rating")
def rating(
    track_id: str,
    body: Rating,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> TrackStatsModel:
    number = parse_id(track_id)
    with db.write() as conn:
        known = conn.execute("SELECT 1 FROM tracks WHERE id = ?", (number,)).fetchone()
        if number is None or not known:
            raise ApiError(404, "not_found", "There is no such track")
        set_rating(conn, profile_id, number, body.rating)
        return load_track_stats(conn, [number], profile_id)[number]
