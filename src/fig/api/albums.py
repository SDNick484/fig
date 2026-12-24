"""GET /api/albums/{trackId}/tracks: the album that a track belongs to.

An AlbumRef names an album by one of its tracks, so this is how it is opened.
Albums are grouped as fig.context_music groups them: an album name and an album
artist, where a compilation with no album artist tag is by Various Artists.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Path

from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel, TrackModel
from fig.db import Database
from fig.errors import ApiError
from fig.tracks import track_models

router = APIRouter()

# The album artist that an album is grouped by. The columns are those of `tracks`.
_GROUP_ARTIST = (
    "CASE WHEN compilation_effective AND album_artist = ''"
    " THEN 'Various Artists' ELSE effective_album_artist END"
)


class AlbumTracks(ApiModel):
    tracks: list[TrackModel]


@router.get("/api/albums/{track_id}/tracks")
def album_tracks(
    track_id: Annotated[int, Path(ge=1, le=2**63 - 1)],
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> AlbumTracks:
    with db.read() as conn:
        album = conn.execute(
            f"SELECT album, {_GROUP_ARTIST} AS group_artist FROM tracks WHERE id = ?",  # noqa: S608
            (track_id,),
        ).fetchone()
        if album is None:
            raise ApiError(404, "not_found", "There is no such track")
        if not album["album"]:
            return AlbumTracks(tracks=[])  # loose tracks are not an album
        # "+missing_since" keeps SQLite from reading nearly the whole library by that index.
        rows = conn.execute(
            "SELECT id FROM tracks WHERE album = ?"  # noqa: S608
            f" AND {_GROUP_ARTIST} = ? AND +missing_since IS NULL"
            " ORDER BY coalesce(disc_no, 1), track_no IS NULL, track_no, title, path",
            (album["album"], album["group_artist"]),
        )
        return AlbumTracks(tracks=track_models(conn, [row["id"] for row in rows], profile_id))
