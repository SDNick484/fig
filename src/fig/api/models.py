"""The shapes in web/src/api/types.ts, and the base for every API model."""

from pydantic import BaseModel, ConfigDict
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
