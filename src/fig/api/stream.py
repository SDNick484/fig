"""The /api/stream routes: prepare a track, then fetch its audio.

Paths come from the database only. No answer holds one.
"""

from dataclasses import dataclass
from typing import Annotated, Literal

import anyio.to_thread
from fastapi import APIRouter, Depends, Request
from pydantic import Field, StrictBool

from fig.api.deps import get_db, parse_id
from fig.api.models import ApiModel
from fig.db import Database
from fig.errors import ApiError
from fig.stream.cache import Key
from fig.stream.choose import AAC_MIME, Quality, choose_stream, original_mime
from fig.stream.files import FileMissing, LibraryUnavailable, OpenFile, open_in_library
from fig.stream.respond import FILE_THREADS, AudioResponse
from fig.stream.transcode import Transcoder

router = APIRouter()

RETRY_AFTER_MS = 500


class PrepareRequest(ApiModel):
    playable: Annotated[list[Annotated[str, Field(max_length=100)]], Field(max_length=100)]
    quality: Quality
    next: StrictBool


class Ready(ApiModel):
    status: Literal["ready"] = "ready"
    url: str
    mime: str
    bytes: int


class Pending(ApiModel):
    status: Literal["pending"] = "pending"
    retry_after_ms: int = RETRY_AFTER_MS


class Failed(ApiModel):
    status: Literal["failed"] = "failed"
    message: str


@dataclass(frozen=True, slots=True)
class _Track:
    id: int
    path: str
    codec: str
    container: str
    bitrate: int | None
    length_ms: int | None


def _track(track_id: str, db: Annotated[Database, Depends(get_db)]) -> _Track:
    number = parse_id(track_id)
    if number is not None:
        with db.read() as conn:
            row = conn.execute(
                "SELECT id, path, codec, container, bitrate, length_ms FROM tracks WHERE id = ?",
                (number,),
            ).fetchone()
        if row is not None:
            return _Track(*row)
    raise ApiError(404, "not_found", "There is no such track")


async def _transcoder(request: Request) -> Transcoder:
    transcoder: Transcoder = request.app.state.transcoder
    return transcoder


Track = Annotated[_Track, Depends(_track)]
Convert = Annotated[Transcoder, Depends(_transcoder)]


def _open(request: Request, track: _Track) -> OpenFile:
    # The file itself decides, not `missing_since`: it may be back since the last scan.
    try:
        return open_in_library(request.app.state.settings.music_dir, track.path)
    except FileMissing:
        raise ApiError(404, "file_missing", "The file of this track is missing") from None
    except LibraryUnavailable:
        message = "The music library cannot be read right now"
        raise ApiError(503, "library_unavailable", message) from None


@router.post("/api/stream/{track_id}/prepare")
async def prepare(
    request: Request, track: Track, body: PrepareRequest, transcoder: Convert
) -> Ready | Pending | Failed:
    via_tunnel = getattr(request.state, "via_tunnel", False)
    stream = choose_stream(track.codec, track.bitrate, body.playable, body.quality, via_tunnel)
    if stream == "aac-160" and transcoder.is_pending(track.id, is_next=body.next):
        return Pending()

    def look() -> Ready | Pending | Failed:
        with _open(request, track) as file:
            size, key = file.size, Key(track.id, file.size, file.mtime_ns)
        if size == 0:
            return Failed(message="The file of this track is empty")
        if stream == "original":
            mime = original_mime(track.codec, track.container)
        else:
            converted = transcoder.cache.find(key)
            if converted is None:
                problem = transcoder.request(key, track.path, track.length_ms, is_next=body.next)
                return Pending() if problem is None else Failed(message=problem)
            mime, size = AAC_MIME, converted
        return Ready(url=f"/api/stream/{track.id}/{stream}", mime=mime, bytes=size)

    return await anyio.to_thread.run_sync(look, limiter=FILE_THREADS)


@router.api_route("/api/stream/{track_id}/original", methods=["GET", "HEAD"])
async def original(request: Request, track: Track) -> AudioResponse:
    file = await anyio.to_thread.run_sync(_open, request, track, limiter=FILE_THREADS)
    return AudioResponse(file, original_mime(track.codec, track.container))


@router.api_route("/api/stream/{track_id}/aac-160", methods=["GET", "HEAD"])
async def aac_160(request: Request, track: Track, transcoder: Convert) -> AudioResponse:
    """Never starts a transcode: only prepare does."""

    def find() -> OpenFile | None:
        with _open(request, track) as file:
            key = Key(track.id, file.size, file.mtime_ns)
        return transcoder.cache.open(key)

    converted = await anyio.to_thread.run_sync(find, limiter=FILE_THREADS)
    if converted is None:
        raise ApiError(404, "not_ready", "This track is not converted yet. Prepare it first")
    return AudioResponse(converted, AAC_MIME)
