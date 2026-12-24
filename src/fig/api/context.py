"""GET /api/context/home and /api/context/{trackId}."""

from typing import Annotated

from fastapi import APIRouter, Depends

from fig import context_music
from fig.api.deps import get_db, parse_id, require_profile
from fig.api.models import AlbumRefModel, ApiModel, TrackModel
from fig.db import Database
from fig.errors import ApiError
from fig.tracks import track_models

router = APIRouter()


class HomeContext(ApiModel):
    recent: list[TrackModel]
    newest: list[AlbumRefModel]
    favorites: list[AlbumRefModel]


class TrackContext(ApiModel):
    favorites: list[TrackModel]
    albums: list[AlbumRefModel]


# Before the route below, which would take "home" for a track id.
@router.get("/api/context/home")
def home(
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> HomeContext:
    with db.read() as conn:
        recent = context_music.recent_tracks(conn, profile_id)
        return HomeContext(
            recent=track_models(conn, recent, profile_id),
            newest=context_music.newest_albums(conn),
            favorites=context_music.favorite_albums(conn, profile_id),
        )


@router.get("/api/context/{track_id}")
def track(
    track_id: str,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> TrackContext:
    with db.read() as conn:
        row = conn.execute(
            "SELECT artist, effective_album_artist, album, compilation_effective"
            " FROM tracks WHERE id = ?",
            (parse_id(track_id),),
        ).fetchone()
        if row is None:
            raise ApiError(404, "not_found", "There is no such track")
        compilation = bool(row["compilation_effective"])
        artist = row["artist"] if compilation else row["effective_album_artist"]
        favorites = context_music.favorite_tracks(conn, profile_id, artist, compilation)
        return TrackContext(
            favorites=track_models(conn, favorites, profile_id),
            albums=context_music.other_albums(conn, artist, compilation, row["album"]),
        )
