"""Covers to choose from: a search of MusicBrainz, and the images of what it found.

A person looks at the candidates, so the search is forgiving, unlike the automatic one
in fig.providers.cover_art_archive: any of the words may match, and the best come first.

What was found is kept in memory, for the web server alone. The images are fetched only
from the Cover Art Archive, by a MusicBrainz ID, whatever the browser sends. The archive
has no rate limit now (https://musicbrainz.org/doc/Cover_Art_Archive/API), but it can
answer 503, which ProviderHttp heeds, and no more than a few are asked for at once.
"""

import asyncio
import io
import logging
import re
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from fastapi.concurrency import run_in_threadpool
from PIL import Image

from fig.api.models import ApiModel
from fig.providers.cover_art_archive import (
    _ID,
    _MOST_RESULTS,
    _SEARCH,
    LARGE,
    SMALL,
    _credits,
    _normal,
    _phrase,
    front_image,
)
from fig.providers.http import ProviderHttp
from fig.providers.service import ProviderService

log = logging.getLogger(__name__)

MOST_CANDIDATES = 12
AT_ONCE = 4  # images fetched at the same time, for everyone together
SEARCH_SECONDS = 3600.0
PICTURE_SECONDS = 24 * 3600.0
_MOST_SEARCHES = 200
_MOST_PICTURE_BYTES = 16 * 1024 * 1024  # of all that are kept
_LARGEST_PICTURE = 1024 * 1024
_MOST_SIDE = 1000  # pixels. What was asked for has at most 250.
# Longer text is cut in the request, so that the address does not grow too long.
_MOST_TEXT = 150
_MOST_WORDS = 20
_FORMATS = {"JPEG": "image/jpeg", "PNG": "image/png", "WEBP": "image/webp", "GIF": "image/gif"}
_YEAR = re.compile(r"[0-9]{4}")


class Candidate(ApiModel):
    id: str  # of a release group
    title: str
    artist: str
    year: int | None


@dataclass(frozen=True, slots=True)
class Picture:
    data: bytes
    media_type: str


_NONE = Picture(b"", "")  # remembered for a release group without a cover


class _Kept[T]:
    """Values for a limited time, up to a total size. The least recently used go first."""

    def __init__(self, seconds: float, most: int, clock: Callable[[], float]) -> None:
        self._seconds = seconds
        self._most = most
        self._clock = clock
        self._lock = threading.Lock()
        self._values: OrderedDict[str, tuple[float, int, T]] = OrderedDict()
        self._size = 0

    def get(self, key: str) -> T | None:
        with self._lock:
            if key not in self._values:
                return None
            until, size, value = self._values[key]
            if until <= self._clock():
                del self._values[key]
                self._size -= size
                return None
            self._values.move_to_end(key)
            return value

    def put(self, key: str, value: T, size: int) -> None:
        with self._lock:
            if key in self._values:
                self._size -= self._values.pop(key)[1]
            self._values[key] = (self._clock() + self._seconds, size, value)
            self._size += size
            while self._size > self._most:
                _, (_, gone, _) = self._values.popitem(last=False)
                self._size -= gone


def default_text(album: str, artist: str) -> str:
    """What to search for when nobody has typed anything."""
    return " ".join(f"{album} {artist}".split())


def _phrases(text: str) -> list[str]:
    """Each word as a quoted phrase, in which nothing is an operator."""
    words = [word for word in text[:_MOST_TEXT].split() if any(map(str.isalnum, word))]
    return [_phrase(word) for word in dict.fromkeys(words)][:_MOST_WORDS]


def _lucene(text: str, album: str, artist: str) -> str:
    """The query for MusicBrainz, or "" if there is nothing to ask for.

    `album` and `artist` are "" for words that somebody typed.
    """
    parts = [f"releasegroup:{word} OR artist:{word}" for word in _phrases(text)]
    if album and artist and len(artist) <= _MOST_TEXT:
        both = f"artist:{_phrase(artist)}"
        if titles := _phrases(album):
            both += f" AND ({' OR '.join(f'releasegroup:{word}' for word in titles)})"
        parts.insert(0, f"({both})")
    return " OR ".join(parts)


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", _normal(text)))


def _candidates(
    groups: list[dict[str, Any]], text: str, album: str, artist: str
) -> list[Candidate]:
    """The best matches first, and otherwise in the order MusicBrainz gave."""
    wanted = _words(text)
    ranked: list[tuple[tuple[bool, float, bool], Candidate]] = []
    seen = set()
    for group in groups:
        id = group["id"].lower()
        if id in seen or not _ID.fullmatch(id):
            continue
        seen.add(id)
        title = group["title"]
        credit = "".join(p["name"] + p.get("joinphrase", "") for p in group["artist-credit"])
        by_artist = bool(artist) and _normal(artist) in _credits(group)
        share = len(wanted & _words(f"{title} {credit}")) / max(1, len(wanted))
        if not by_artist and share < 0.5:
            continue
        same_title = bool(album) and _normal(title) == _normal(album)
        year = _YEAR.match(group.get("first-release-date") or "")
        ranked.append(
            (
                (not by_artist, -share, not same_title),
                Candidate(id=id, title=title, artist=credit, year=int(year[0]) if year else None),
            )
        )
    ranked.sort(key=lambda one: one[0])
    return [candidate for _, candidate in ranked[:MOST_CANDIDATES]]


def _checked(data: bytes) -> Picture:
    """The image as it came, if its header says that it is a small one.

    It is not decoded here, so it need not wait for the images that are.
    """
    if len(data) > _LARGEST_PICTURE:
        raise ValueError("too large a file")
    with Image.open(io.BytesIO(data), formats=tuple(_FORMATS)) as image:
        if max(image.size) > _MOST_SIDE:
            raise ValueError("too many pixels")
        return Picture(data, _FORMATS[str(image.format)])


class CoverSearch:
    """One for the web server, which everyone shares."""

    def __init__(
        self, providers: ProviderService, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._providers = providers
        self._searches: _Kept[list[Candidate]] = _Kept(SEARCH_SECONDS, _MOST_SEARCHES, clock)
        self._pictures: _Kept[Picture] = _Kept(PICTURE_SECONDS, _MOST_PICTURE_BYTES, clock)
        self._turns = asyncio.Semaphore(AT_ONCE)

    def search(self, text: str, album: str, artist: str) -> list[Candidate] | None:
        """The candidates, or None if there is no answer now. Blocks.

        The album and its artist count only while `text` is what default_text() makes of
        them, so the same text finds the same, typed or not.
        """
        # Tags can hold control characters, which no title in MusicBrainz has.
        text, album, artist = (
            " ".join("".join(c if c.isprintable() else " " for c in given).split())
            for given in (text, album, artist)
        )
        if text != default_text(album, artist):
            album = artist = ""
        query = _lucene(text, album, artist)
        if not query:
            return []
        key = "\n".join((text, album, artist))
        found = self._searches.get(key)
        if found is None:
            try:
                response = self._providers.http("cover-search").get(
                    _SEARCH, {"query": query, "fmt": "json", "limit": _MOST_RESULTS}
                )
                response.raise_for_status()
                found = _candidates(response.json()["release-groups"], text, album, artist)
            except Exception as error:  # only the type: the text may hold the query
                log.warning("cover search: try later (%s)", type(error).__name__)
                return None
            self._searches.put(key, found, 1)
        return found

    async def picture(self, id: str) -> Picture | None:
        """A small image of the release group's cover, or None if it has none.

        Raises an Exception if there is no answer now. Those who wait for their turn hold
        no thread, which the rest of fig needs.
        """
        id = id.lower()
        found = self._pictures.get(id)
        if found is None:
            async with self._turns:
                # Someone else may have fetched it while this one waited.
                found = self._pictures.get(id)
                if found is None:
                    found = await run_in_threadpool(self._fetch_picture, id)
        return found if found.data else None

    def _fetch_picture(self, id: str) -> Picture:
        data = front_image(self._image_http(), "release-group", id, SMALL)
        found = _NONE
        if data is not None:
            try:
                found = _checked(data)
            except Exception as error:  # a damaged image can make a parser raise anything
                log.warning("cover candidate: refused an image (%s)", type(error).__name__)
        self._pictures.put(id, found, len(found.data) + 200)
        return found

    def large(self, id: str) -> bytes | None:
        """The image to keep as a cover, or None if there is none. Blocks, and may raise."""
        return front_image(self._image_http(), "release-group", id.lower(), LARGE)

    def _image_http(self) -> ProviderHttp:
        # Apart from the search, so that a busy archive does not stop that.
        return self._providers.http("cover-image")
