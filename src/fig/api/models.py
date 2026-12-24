"""The shapes in web/src/api/types.ts, and the base for every API model."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    """camelCase in JSON, and Python names are accepted in code."""

    model_config = ConfigDict(
        alias_generator=to_camel,
        validate_by_alias=True,
        validate_by_name=True,
        serialize_by_alias=True,
    )


class TrackStatsModel(ApiModel):
    play_count: int
    skip_count: int
    score: float | None
    rating: int | None  # 0 to 10, in half stars
    first_played: int | None
    last_played: int | None


class TrackModel(ApiModel):
    id: int
    title: str
    artist: str
    album_artist: str
    album: str
    year: int | None
    genre: str
    composer: str
    track_no: int | None
    disc_no: int | None
    length_ms: int
    codec: str
    bitrate: int | None
    missing: bool
    stats: TrackStatsModel


class AlbumRefModel(ApiModel):
    album: str
    album_artist: str
    year: int | None
    track_count: int
    cover_track_id: int


class PlayEventModel(ApiModel):
    """Strict, so that "1" and true are not taken for numbers."""

    id: str = Field(strict=True, pattern=r"^[A-Za-z0-9_-]{1,64}$")  # made by the browser
    track_id: int = Field(strict=True)
    kind: Literal["play", "skip"]
    fraction: float = Field(strict=True, allow_inf_nan=False)
    at: float = Field(strict=True, allow_inf_nan=False)  # Unix seconds
    # When the sound first moved. Older clients do not send it.
    started_at: float | None = Field(default=None, strict=True, allow_inf_nan=False)


class ProfileSettingsModel(ApiModel):
    moodbar_style: Literal["normal", "angry", "frozen", "happy", "system"]


class ProfileModel(ApiModel):
    """A profile as the API shows it. Its email is never part of it."""

    id: int
    name: str
    color: str
    settings: ProfileSettingsModel


class ProfileListModel(ApiModel):
    profiles: list[ProfileModel]
    suggested_id: int | None
