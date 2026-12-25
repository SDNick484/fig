"""Artists that the same people listen to, from ListenBrainz.

ListenBrainz knows an artist by the MusicBrainz ID. It comes from the tags, or else from
MusicBrainz: from the albums that the library has by the artist, or from the name when
only one artist has it. Many artists share a name, and the wrong one's similar artists are
worse than none, so whenever it is not certain who is meant, the answer is "not found".

A request holds an artist's name with titles of albums, or an ID, and nothing else.

The address belongs to ListenBrainz's experimental service. The documented one gives a
random part of the similar artists, without an order.

https://labs.api.listenbrainz.org/similar-artists
https://musicbrainz.org/doc/MusicBrainz_API/Search
"""

import json
import math
from typing import Any

from fig.context_music import VARIOUS_ARTISTS
from fig.providers.base import Found, NotFound, Result, SimilarPayload, TrackQuery
from fig.providers.cover_art_archive import (
    _ID,
    _MOST_RESULTS,
    _normal,
    _phrase,
    exact_matches,
    search_groups,
)
from fig.providers.http import ProviderHttp

SIMILAR = "https://labs.api.listenbrainz.org/similar-artists/json"
ALGORITHM = (
    "session_based_days_7500_session_300_contribution_5_threshold_10_limit_100_filter_True_skip_30"
)
ARTISTS = "https://musicbrainz.org/ws/2/artist/"
# MusicBrainz's own entries for "Various Artists" and "[unknown]", which tags may name.
_NOBODY = {"89ad4ac3-39f7-470e-963a-56509c546377", "125ec42a-7229-4250-afc5-e057484327fe"}
MOST_ALBUMS = 5  # asked about at once
_MOST_TEXT = 150  # A longer name or title is not asked about, so the address stays short.


def artist_id(mbid: str) -> str | None:
    """The ID in one form, or None if it is not one of an artist."""
    mbid = mbid.lower()
    return mbid if _ID.fullmatch(mbid) and mbid not in _NOBODY else None


def _albums(q: TrackQuery) -> list[str]:
    """Titles of albums that are by the artist, and not only have a song by them."""
    own = not q.compilation and _normal(q.album_artist or q.artist) == _normal(q.artist)
    titles = [q.album, *q.other_albums] if own else [*q.other_albums]
    usable = {
        _normal(title): title.strip()
        for title in reversed(titles)
        if title.strip() and len(title) <= _MOST_TEXT
    }
    return list(reversed(usable.values()))[:MOST_ALBUMS]


def _by_albums(http: ProviderHttp, albums: list[str], artist: str) -> tuple[bool, str | None]:
    """Whether MusicBrainz has any of the albums, and the one artist that they are all by."""
    groups = search_groups(http, albums, artist)
    by_album = [
        {
            tuple(part["artist"]["id"] for part in group["artist-credit"])
            for group in exact_matches(groups, album, artist)
        }
        for album in albums
    ]
    known = [credits for credits in by_album if credits]
    if not known:
        return False, None
    # Two artists of one name may both have an album with this title. Another album can tell.
    # If none can, or if two albums say different artists, it is not certain who is meant.
    common = set.intersection(*known)
    credit = common.pop() if len(common) == 1 else ()
    return True, credit[0] if len(credit) == 1 else None


def _by_name(http: ProviderHttp, artist: str) -> str | None:
    """The only artist with exactly this name."""
    response = http.get(
        ARTISTS, {"query": f"artist:{_phrase(artist)}", "fmt": "json", "limit": _MOST_RESULTS}
    )
    response.raise_for_status()
    ids = {
        found["id"]
        for found in response.json()["artists"]
        if _normal(found["name"]) == _normal(artist)
    }
    return ids.pop() if len(ids) == 1 else None


def _find(q: TrackQuery, http: ProviderHttp) -> str | None:
    if tagged := artist_id(q.mb_artist_id):
        return tagged
    artist = q.artist.strip()
    if not artist or len(artist) > _MOST_TEXT or _normal(artist) == _normal(VARIOUS_ARTISTS):
        return None
    found = None
    known = False
    if albums := _albums(q):
        known, found = _by_albums(http, albums, artist)
    if not known:
        found = _by_name(http, artist)
    return None if found is None else artist_id(found)


def _similar(answer: Any) -> list[tuple[str, float]]:
    """The names with their scores as a share of the highest. Raises for a wrong shape."""
    if not isinstance(answer, list):
        raise TypeError("not a list")
    scores: list[tuple[str, float]] = []
    for item in answer:
        name, score = item["name"], item["score"]
        # bool is an int, and JSON as Python reads it has Infinity and NaN.
        if not isinstance(name, str) or isinstance(score, bool):
            raise TypeError("not a name and a score")
        if not math.isfinite(score) or score <= 0:
            raise ValueError("not a score")
        if name.strip():
            scores.append((name, float(score)))
    scores.sort(key=lambda one: -one[1])
    return [(name, score / scores[0][1]) for name, score in scores]


class ListenBrainzArtists:
    name = "listenbrainz-artists"
    kind = "similar"
    min_interval = 0.0  # each of the two hosts has its own

    def cache_key(self, q: TrackQuery) -> str:
        if tagged := artist_id(q.mb_artist_id):
            return json.dumps(["id", tagged])
        return json.dumps(["name", _normal(q.artist), *map(_normal, _albums(q))])

    def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result[SimilarPayload]:
        mbid = _find(q, http)
        if mbid is None:
            return NotFound()
        response = http.get(SIMILAR, {"artist_mbids": mbid, "algorithm": ALGORITHM})
        response.raise_for_status()
        artists = _similar(response.json())
        return Found(SimilarPayload(artists)) if artists else NotFound()


PROVIDER = ListenBrainzArtists()
