"""The /api/playlists routes."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Response
from fastapi.responses import JSONResponse
from pydantic import Field, StrictInt, StringConstraints

from fig import playlists
from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel
from fig.db import Database

router = APIRouter()

MOST_TRACKS = 10_000

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
TrackIds = Annotated[list[StrictInt], Field(max_length=MOST_TRACKS)]
Kind = Literal["static", "smart"]
ProfileId = Annotated[int, Depends(require_profile)]
Db = Annotated[Database, Depends(get_db)]


class Summary(ApiModel):
    id: int
    name: str
    kind: Kind
    revision: int
    track_count: int  # 0 for a smart playlist


class PlaylistList(ApiModel):
    playlists: list[Summary]


class Playlist(ApiModel):
    id: int
    name: str
    kind: Kind
    revision: int
    track_ids: list[int]


class NewPlaylist(ApiModel):
    name: Name
    track_ids: TrackIds


class Created(ApiModel):
    id: int
    revision: int


class Contents(ApiModel):
    track_ids: TrackIds
    base_revision: StrictInt
    force: bool = False


class Saved(ApiModel):
    revision: int


class Change(ApiModel):
    name: Name | None = None
    position: Annotated[StrictInt, Field(ge=0)] | None = None


@router.get("/api/playlists")
def list_playlists(profile_id: ProfileId, db: Db) -> PlaylistList:
    with db.read() as conn:
        rows = playlists.list_for(conn, profile_id)
    return PlaylistList(playlists=[Summary(**dict(row)) for row in rows])


@router.post("/api/playlists")
def create_playlist(new: NewPlaylist, profile_id: ProfileId, db: Db) -> Created:
    with db.write() as conn:
        playlist_id = playlists.create(conn, profile_id, new.name, track_ids=new.track_ids)
    return Created(id=playlist_id, revision=1)


@router.get("/api/playlists/{playlist_id}")
def read_playlist(playlist_id: int, profile_id: ProfileId, db: Db) -> Playlist:
    with db.read() as conn:
        row = playlists.find(conn, profile_id, playlist_id)
        return Playlist(
            id=row["id"],
            name=row["name"],
            kind=row["kind"],
            revision=row["revision"],
            track_ids=playlists.track_ids(conn, playlist_id),
        )


@router.put("/api/playlists/{playlist_id}", response_model=Saved)
def save_playlist(
    playlist_id: int, contents: Contents, profile_id: ProfileId, db: Db
) -> Saved | JSONResponse:
    try:
        with db.write() as conn:
            revision = playlists.replace(
                conn,
                profile_id,
                playlist_id,
                contents.track_ids,
                base_revision=contents.base_revision,
                force=contents.force,
            )
    except playlists.StaleRevision as stale:
        # The usual error shape, with the current revision beside it.
        error = {"code": "stale_revision", "message": "The playlist changed after it was loaded"}
        return JSONResponse({"error": error, "revision": stale.revision}, status_code=409)
    return Saved(revision=revision)


@router.patch("/api/playlists/{playlist_id}", status_code=204, response_class=Response)
def change_playlist(playlist_id: int, change: Change, profile_id: ProfileId, db: Db) -> None:
    with db.write() as conn:
        playlists.find(conn, profile_id, playlist_id)
        if change.name is not None:
            playlists.rename(conn, profile_id, playlist_id, change.name)
        if change.position is not None:
            playlists.move(conn, profile_id, playlist_id, change.position)


@router.delete("/api/playlists/{playlist_id}", status_code=204, response_class=Response)
def delete_playlist(playlist_id: int, profile_id: ProfileId, db: Db) -> None:
    with db.write() as conn:
        playlists.delete(conn, profile_id, playlist_id)
