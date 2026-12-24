"""GET /api/lyrics/{trackId}. Lyrics are the same for everyone, so no profile is needed."""

from typing import Annotated

from fastapi import APIRouter, Depends, Request

from fig.api.deps import get_db, parse_id
from fig.api.models import ApiModel
from fig.db import Database
from fig.errors import ApiError
from fig.lyrics.service import Status, find_lyrics

router = APIRouter()


class LineModel(ApiModel):
    ms: int
    text: str


class LyricsModel(ApiModel):
    status: Status
    instrumental: bool
    plain: str
    lines: list[LineModel] | None
    source: str


# `def`, not `async def`: files and providers block.
@router.get("/api/lyrics/{track_id}")
def lyrics(
    track_id: str, request: Request, db: Annotated[Database, Depends(get_db)]
) -> LyricsModel:
    number = parse_id(track_id)
    state = request.app.state
    found = None if number is None else find_lyrics(db, state.settings, state.providers, number)
    if found is None:
        raise ApiError(404, "not_found", "There is no such track")
    return LyricsModel.model_validate(found, from_attributes=True)
