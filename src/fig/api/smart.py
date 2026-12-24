"""The /api/smart routes."""

import json
import sqlite3
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import StrictInt

from fig import playlists
from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel, TrackModel
from fig.api.playlists import Created, Name, Saved
from fig.db import Database
from fig.errors import ApiError
from fig.smart.rules import RuleError, parse_rules
from fig.smart.sql import matching_ids
from fig.tracks import track_models

PREVIEWED = 10


class _RuleRoute(APIRoute):
    """Answers refused rules with the usual error, and the term at fault beside it."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def answer(request: Request) -> Response:
            try:
                return await handler(request)
            except RuleError as refused:
                error = {"code": "bad_rule", "message": refused.message}
                return JSONResponse({"error": error, "term": refused.term}, status_code=400)

        return answer


router = APIRouter(route_class=_RuleRoute)

ProfileId = Annotated[int, Depends(require_profile)]
Db = Annotated[Database, Depends(get_db)]


class NewSmart(ApiModel):
    name: Name
    rules: Any  # parse_rules checks it, to say which term is wrong


class Changed(ApiModel):
    name: Name | None = None
    rules: Any
    base_revision: StrictInt


class Smart(ApiModel):
    id: int
    name: str
    revision: int
    rules: dict[str, Any]


class TrackList(ApiModel):
    track_ids: list[int]


class Query(ApiModel):
    rules: Any


class Preview(ApiModel):
    count: int  # after the limit
    tracks: list[TrackModel]


def _find(conn: sqlite3.Connection, profile_id: int, playlist_id: int) -> sqlite3.Row:
    row = playlists.find(conn, profile_id, playlist_id)
    if row["kind"] != "smart":
        raise ApiError(404, "not_found", "No such smart playlist")
    return row


@router.post("/api/smart/preview")
def preview(query: Query, profile_id: ProfileId, db: Db) -> Preview:
    rules = parse_rules(query.rules)
    with db.read() as conn:
        ids = matching_ids(conn, rules, profile_id)
        return Preview(count=len(ids), tracks=track_models(conn, ids[:PREVIEWED], profile_id))


@router.post("/api/smart", status_code=201)
def create_smart(new: NewSmart, profile_id: ProfileId, db: Db) -> Created:
    rules = parse_rules(new.rules)
    with db.write() as conn:
        playlist_id = playlists.create(conn, profile_id, new.name, rules=rules.to_json())
    return Created(id=playlist_id, revision=1)


@router.get("/api/smart/{playlist_id}")
def read_smart(playlist_id: int, profile_id: ProfileId, db: Db) -> Smart:
    with db.read() as conn:
        row = _find(conn, profile_id, playlist_id)
    return Smart(
        id=row["id"],
        name=row["name"],
        revision=row["revision"],
        rules=json.loads(row["rules"]),
    )


@router.put("/api/smart/{playlist_id}", response_model=Saved)
def save_smart(
    playlist_id: int, changed: Changed, profile_id: ProfileId, db: Db
) -> Saved | JSONResponse:
    try:
        with db.write() as conn:
            _find(conn, profile_id, playlist_id)
            revision = playlists.set_rules(
                conn,
                profile_id,
                playlist_id,
                parse_rules(changed.rules).to_json(),
                base_revision=changed.base_revision,
            )
            if changed.name is not None:
                playlists.rename(conn, profile_id, playlist_id, changed.name)
    except playlists.StaleRevision as stale:
        # The same answer as PUT /api/playlists/{id}.
        error = {"code": "stale_revision", "message": "The playlist changed after it was loaded"}
        return JSONResponse({"error": error, "revision": stale.revision}, status_code=409)
    return Saved(revision=revision)


@router.get("/api/smart/{playlist_id}/tracks")
def smart_tracks(playlist_id: int, profile_id: ProfileId, db: Db) -> TrackList:
    with db.read() as conn:
        row = _find(conn, profile_id, playlist_id)
        rules = parse_rules(json.loads(row["rules"]))
        return TrackList(track_ids=matching_ids(conn, rules, profile_id))
