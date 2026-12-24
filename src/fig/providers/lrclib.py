# Lyrics from LRCLIB, https://lrclib.net/docs. Ported from Clementine,
# src/songinfo/lyricsfetcher.cpp, commit de961d081.
#
# Copyright 2026, John Maguire <john.maguire@gmail.com>
#
# Clementine is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Clementine is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Clementine.  If not, see <http://www.gnu.org/licenses/>.
"""The LRCLIB lyrics provider: an exact match first, then a strict pick from a search.

No lyrics are better than wrong ones. Artist and title must be equal apart from case,
accents, punctuation, and a note that the title is a remaster. A version, a featured
artist, or another spelling of the credit is another song.

Without the song's length, a match by name is taken for its words only. Its times,
or its claim to have no words, may belong to another cut of the song.
"""

import json
import math
import re
import unicodedata
from typing import Any

from fig.lyrics.lrc import plain_words, timed_words
from fig.providers.base import Found, LyricsPayload, NotFound, Result, TrackQuery
from fig.providers.http import ProviderHttp
from fig.text import fold

API = "https://lrclib.net/api/"
# How far a result's length may be from the song's.
TOLERANCE = 10
# /api/get refuses a longer duration.
MAX_DURATION = 3600

_NOTE = (
    r"(?:(?:19|20)\d\d\s+)?(?:digital(?:ly)?\s+)?remaster(?:ed)?"
    r"(?:\s+version)?(?:\s+(?:19|20)\d\d)?"
)
# "(Remastered 2011)", "[2011 Remaster]", or " - Remastered" at the end of a title.
_REMASTER = re.compile(
    rf"\s*(?:\(\s*{_NOTE}\s*\)|\[\s*{_NOTE}\s*\]|\s[-\u2013\u2014]\s+{_NOTE})\s*$",
    re.IGNORECASE,
)


def _without_remaster(title: str) -> str:
    return _REMASTER.sub("", title) or title


def _comparable(text: str) -> str:
    """Letters, numbers, and marks, so that "AC/DC" matches "ACDC"."""
    folded = fold(text) or ""
    kept = "".join(c for c in folded if unicodedata.category(c)[0] in "LNM")
    # A name made of punctuation alone, such as "!!!", is compared as it is.
    return kept or " ".join(folded.split())


def _seconds(length_ms: int | None) -> int | None:
    """Whole seconds, or None when the length is not known."""
    return ((length_ms or 0) + 500) // 1000 or None


def _text(value: object) -> str:
    return value if isinstance(value, str) else ""


def _payload(record: dict[str, Any]) -> LyricsPayload | None:
    """What a record holds, or None when it has no words and is not instrumental."""
    if record.get("instrumental") is True:
        return LyricsPayload("", None, True, "lrclib")
    synced = _text(record.get("syncedLyrics"))
    timed = timed_words(synced)
    plain = _text(record.get("plainLyrics")).strip()
    if not plain:
        plain = timed.plain if timed else plain_words(synced)
    if not plain:
        return None
    return LyricsPayload(plain, synced if timed else None, False, "lrclib")


def _judge(
    record: dict[str, Any], artist: str, title: str, seconds: int | None
) -> tuple[int, LyricsPayload] | None:
    """How far off in seconds, and the lyrics, or None when the record will not do."""
    if _comparable(_text(record.get("artistName"))) != _comparable(artist):
        return None
    name = _without_remaster(_text(record.get("trackName")))
    if _comparable(name) != _comparable(_without_remaster(title)):
        return None
    payload = _payload(record)
    if payload is None:
        return None
    if seconds is None:
        if payload.instrumental:
            return None
        return 0, LyricsPayload(payload.plain, None, False, payload.source)
    duration = record.get("duration")
    # bool is an int, and JSON as Python reads it has Infinity and NaN.
    if isinstance(duration, bool) or not isinstance(duration, int | float):
        return None
    if not math.isfinite(duration):
        return None
    distance = abs(int(duration + 0.5) - seconds)
    return (distance, payload) if distance <= TOLERANCE else None


class Lrclib:
    name = "lrclib"
    kind = "lyrics"
    # About 85 a minute. LRCLIB allows an identified client about 90.
    min_interval = 0.7

    def cache_key(self, q: TrackQuery) -> str:
        parts = [q.artist.strip(), q.title.strip(), q.album.strip(), _seconds(q.length_ms)]
        return json.dumps(parts)

    def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result[LyricsPayload]:
        artist, title, album = q.artist.strip(), q.title.strip(), q.album.strip()
        if not artist or not title:
            return NotFound()
        seconds = _seconds(q.length_ms)

        if seconds is not None and seconds <= MAX_DURATION:
            params: dict[str, str | int] = {
                "artist_name": artist,
                "track_name": title,
                "duration": seconds,
            }
            if album:
                params["album_name"] = album
            response = http.get(API + "get", params)
            if response.status_code != 404:
                response.raise_for_status()
                # The server matches loosely, so its answer is judged like any other.
                exact = _judge(response.json(), artist, title, seconds)
                if exact is not None:
                    return Found(exact[1])

        # The search matches every word, so a remaster note would hide the song.
        response = http.get(
            API + "search", {"artist_name": artist, "track_name": _without_remaster(title)}
        )
        response.raise_for_status()
        records = response.json()
        if not isinstance(records, list):
            raise ValueError("the search answer is not a list")
        matches = [m for r in records if (m := _judge(r, artist, title, seconds)) is not None]
        if not matches:
            return NotFound()
        # The closest, and at the same distance one with times.
        return Found(min(matches, key=lambda m: (m[0], m[1].lrc is None))[1])


PROVIDER = Lrclib()
