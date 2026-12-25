"""The interface that lyrics, wiki, cover, and similar artist providers share.

A provider is an instance with `name`, `kind`, `min_interval`, `cache_key(q)`, and
`fetch(q, http)`, listed in fig.providers.registry. The kinds are "lyrics" (answers
LyricsPayload), "wiki" (WikiPayload), "cover" (CoverPayload), and "similar"
(SimilarPayload). Registry order is the order in which providers of a kind are asked.

The wiki sub-kind is `TrackQuery.about` ("artist", "album", or "title"), not three
kinds, so that one provider instance serves all three. The service sets
`TrackQuery.language` from the settings. So `cache_key` must include everything that
changes the answer, `about` and `language` among them.

`fetch` runs in a worker thread and may block. It makes requests only through `http`:

- `http.get` returns the response for any answer the provider has to judge, such as
  200 or 404. Call `response.raise_for_status()` for a status you do not expect.
- When a request cannot be made or answered now (rate limit, back-off, server error,
  refused redirect), `http.get` raises fig.providers.http.Unavailable. Let it pass.
- Any exception from `fetch`, invalid JSON included, counts as TryLater and is not
  cached. So parse without catching, and return NotFound only when the answer is a
  clear "there is none" or the query lacks what is needed.

`min_interval` is the least time in seconds between the starts of two `http.get`
calls of this provider. A redirect does not count as another. A provider that makes
two calls in one lookup waits between them, so keep it well under five seconds, the
longest a call waits for its turn. Limits that belong to a host, whoever asks, are in
fig.providers.http.HOST_INTERVALS.
"""

import sqlite3
from dataclasses import dataclass
from typing import TYPE_CHECKING, ClassVar, Literal, Protocol

if TYPE_CHECKING:
    from fig.providers.http import ProviderHttp

About = Literal["artist", "album", "title"]


@dataclass(frozen=True, slots=True, kw_only=True)
class TrackQuery:
    """What a provider may know about a track. Nothing about the listener."""

    track_id: int
    title: str = ""
    artist: str = ""
    album: str = ""
    album_artist: str = ""  # as tagged, often ""
    compilation: bool = False  # then the artist to search for is `artist`
    year: int | None = None
    length_ms: int | None = None
    mb_artist_id: str = ""
    mb_album_artist_id: str = ""
    mb_release_id: str = ""
    mb_release_group_id: str = ""
    mb_recording_id: str = ""
    # Similar artists only: more albums of `artist`, which tell it from others of its name.
    other_albums: tuple[str, ...] = ()
    about: About | None = None  # wiki only
    language: str = "en"


_COLUMNS = (
    "title",
    "artist",
    "album",
    "album_artist",
    "year",
    "length_ms",
    "mb_artist_id",
    "mb_album_artist_id",
    "mb_release_id",
    "mb_release_group_id",
    "mb_recording_id",
)


def track_query(
    conn: sqlite3.Connection, track_id: int, about: About | None = None
) -> TrackQuery | None:
    """The query for one row of `tracks`, or None when there is no such row."""
    row = conn.execute(
        f"SELECT {', '.join(_COLUMNS)}, compilation_effective FROM tracks WHERE id = ?",  # noqa: S608
        (track_id,),
    ).fetchone()
    if row is None:
        return None
    return TrackQuery(
        track_id=track_id,
        about=about,
        compilation=bool(row["compilation_effective"]),
        **{column: row[column] for column in _COLUMNS},
    )


# A payload's VERSION goes up when its fields change meaning. Cached rows of another
# version, or with other field names, are ignored and asked for again.


@dataclass(frozen=True, slots=True)
class LyricsPayload:
    VERSION: ClassVar[int] = 1
    plain: str
    lrc: str | None
    instrumental: bool
    source: str


@dataclass(frozen=True, slots=True)
class WikiPayload:
    VERSION: ClassVar[int] = 1
    title: str
    extract: str
    url: str
    thumbnail: str | None
    source: str


@dataclass(frozen=True, slots=True)
class CoverPayload:
    """Never cached: the table only remembers that a cover was found."""

    data: bytes
    source: str


@dataclass(frozen=True, slots=True)
class SimilarPayload:
    VERSION: ClassVar[int] = 1
    artists: list[tuple[str, float]]  # name, and how similar from 0 to 1, the best first

    def __post_init__(self) -> None:
        # The cache has lists in place of the pairs. Anything else raises here.
        pairs = [(str(name), float(value)) for name, value in self.artists]
        object.__setattr__(self, "artists", pairs)


@dataclass(frozen=True, slots=True)
class Found[T]:
    value: T


@dataclass(frozen=True, slots=True)
class NotFound:
    pass


@dataclass(frozen=True, slots=True)
class TryLater:
    seconds: float


type Result[T] = Found[T] | NotFound | TryLater


class Provider[T](Protocol):
    name: str  # unique, and the cache is filed under it
    kind: str
    min_interval: float

    def cache_key(self, q: TrackQuery) -> str: ...

    def fetch(self, q: TrackQuery, http: "ProviderHttp") -> Result[T]: ...
