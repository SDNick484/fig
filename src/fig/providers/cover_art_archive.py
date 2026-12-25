"""Front covers from the Cover Art Archive.

With MusicBrainz IDs, the archive is asked for the release and then the release
group. Without them, MusicBrainz is searched for the release group, and only an
exact match is taken: a wrong cover is worse than none.

https://musicbrainz.org/doc/Cover_Art_Archive/API
https://musicbrainz.org/doc/MusicBrainz_API/Search
https://musicbrainz.org/doc/MusicBrainz_API/Rate_Limiting
"""

import json
import re
import unicodedata
from collections.abc import Sequence
from typing import Any

from fig.context_music import VARIOUS_ARTISTS
from fig.providers.base import CoverPayload, Found, NotFound, Result, TrackQuery
from fig.providers.http import ProviderHttp
from fig.text import fold

SOURCE = "coverartarchive"
_ARCHIVE = "https://coverartarchive.org"
_SEARCH = "https://musicbrainz.org/ws/2/release-group/"
_MOST_RESULTS = 100
SMALL, LARGE = 250, 1200  # sizes of an image, in pixels
_ID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}")
# MusicBrainz writes typographic apostrophes, quotes, and hyphens. Tags often do not.
_PLAIN = str.maketrans(
    dict.fromkeys("\u2018\u2019\u02bc", "'")
    | dict.fromkeys("\u201c\u201d", '"')
    | dict.fromkeys("\u2010\u2011\u2012\u2013\u2014\u2212", "-")
)


def _normal(text: str) -> str:
    folded = fold(unicodedata.normalize("NFKC", text)) or ""
    return " ".join(folded.translate(_PLAIN).split())


def _artist(q: TrackQuery) -> str:
    """The artist that the album is grouped by, as in fig.context_music."""
    return q.album_artist or (VARIOUS_ARTISTS if q.compilation else q.artist)


def _phrase(text: str) -> str:
    """A quoted Lucene phrase."""
    escaped = text.replace("\\", "\\\\").replace('"', '\\"')
    return f'"{escaped}"'


def _credits(group: dict[str, Any]) -> set[str]:
    """The artist credit as printed, and with each artist's own name."""
    credit = group["artist-credit"]
    return {
        _normal(
            "".join(
                name + part.get("joinphrase", "") for part, name in zip(credit, names, strict=True)
            )
        )
        for names in (
            [part["name"] for part in credit],
            [part["artist"]["name"] for part in credit],
        )
    }


def search_groups(http: ProviderHttp, albums: Sequence[str], artist: str) -> list[dict[str, Any]]:
    """What MusicBrainz finds for any of `albums` by `artist`, near misses among it."""
    titles = " OR ".join(f"releasegroup:{_phrase(album)}" for album in albums)
    if len(albums) > 1:
        titles = f"({titles})"
    response = http.get(
        _SEARCH,
        {
            "query": f"{titles} AND artist:{_phrase(artist)}",
            "fmt": "json",
            "limit": _MOST_RESULTS,
        },
    )
    response.raise_for_status()
    groups: list[dict[str, Any]] = response.json()["release-groups"]
    return groups


def exact_matches(groups: list[dict[str, Any]], album: str, artist: str) -> list[dict[str, Any]]:
    """Those of the release groups with this title and this artist."""
    wanted_album, wanted_artist = _normal(album), _normal(artist)
    return [
        group
        for group in groups
        if _normal(group["title"]) == wanted_album and wanted_artist in _credits(group)
    ]


def _best_match(groups: list[dict[str, Any]], album: str, artist: str) -> str | None:
    """The ID of the one release group with this title and artist, or None.

    A plain album is better than a single, an EP, a compilation, or a live album of
    the same name. Two that are equally good are no answer.
    """
    matches = exact_matches(groups, album, artist)
    albums = [
        group
        for group in matches
        if group.get("primary-type") == "Album" and not group.get("secondary-types")
    ]
    best = {group["id"] for group in albums or matches}
    return best.pop() if len(best) == 1 else None


def front_image(http: ProviderHttp, entity: str, mbid: str, size: int) -> bytes | None:
    """The front cover of a "release" or a "release-group", or None if it has none.

    `mbid` must be a MusicBrainz ID, because it becomes part of the address. The sizes
    are 250, 500, and 1200 pixels.
    """
    if not _ID.fullmatch(mbid):
        raise ValueError("not a MusicBrainz ID")
    response = http.get(f"{_ARCHIVE}/{entity}/{mbid}/front-{size}")
    if response.status_code == 404:
        return None
    response.raise_for_status()
    return response.content


class CoverArtArchive:
    name = SOURCE
    kind = "cover"
    min_interval = 1.0

    def cache_key(self, q: TrackQuery) -> str:
        return json.dumps([q.mb_release_id, q.mb_release_group_id, q.album, _artist(q)])

    def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result[CoverPayload]:
        album, artist = q.album.strip(), _artist(q).strip()
        if not album or not artist:
            return NotFound()
        ids = [
            (entity, mbid)
            for entity, mbid in (
                ("release", q.mb_release_id),
                ("release-group", q.mb_release_group_id),
            )
            if _ID.fullmatch(mbid)
        ]
        if not ids:
            group = self._search(http, album, artist)
            ids = [] if group is None else [("release-group", group)]
        for entity, mbid in ids:
            image = front_image(http, entity, mbid, LARGE)
            if image is not None:
                return Found(CoverPayload(image, SOURCE))
        return NotFound()

    def _search(self, http: ProviderHttp, album: str, artist: str) -> str | None:
        found = _best_match(search_groups(http, [album], artist), album, artist)
        return found if found is not None and _ID.fullmatch(found) else None


PROVIDER = CoverArtArchive()
