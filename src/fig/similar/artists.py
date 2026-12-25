"""What is known about artists that go with the starting ones, and the switch for it.

This reads the database and asks nobody. The lookups are in fig.similar.job.

An artist is a folded name here, as in fig.similar.score, and the library may hold two
artists of one name. When the tags say so, nothing is looked up or used for that name.
"""

import json
import sqlite3
import time
from collections.abc import Iterable
from dataclasses import dataclass, field

from fig.providers.base import Found, SimilarPayload, TrackQuery
from fig.providers.cache import cached_answers
from fig.providers.cover_art_archive import _normal
from fig.providers.listenbrainz_artists import MOST_ALBUMS, PROVIDER, artist_id
from fig.text import fold

_SWITCH = "similar_artists"

# The switch. It holds for the whole house, and is off until somebody turns it on.


def switched_on(conn: sqlite3.Connection) -> bool:
    row = conn.execute("SELECT value FROM house_settings WHERE key = ?", (_SWITCH,)).fetchone()
    return row is not None and json.loads(row["value"]) is True


def switch(conn: sqlite3.Connection, on: bool) -> None:
    conn.execute(
        "INSERT INTO house_settings (key, value) VALUES (?, ?)"
        " ON CONFLICT (key) DO UPDATE SET value = excluded.value",
        (_SWITCH, json.dumps(on)),
    )


# What is known.


@dataclass(slots=True)
class _Artist:
    track_id: int  # the first of their tracks
    name: str  # as it is tagged there
    ids: set[str] = field(default_factory=set)
    albums: dict[str, str] = field(default_factory=dict)  # by them alone, by comparable title


def queries(conn: sqlite3.Connection, artists: Iterable[str]) -> dict[str, TrackQuery]:
    """What to ask for each folded name, in their order.

    A name without a track is left out, and so is one that the tags give to two artists. The
    same library gives the same queries, so that an answer is found again in the cache.
    """
    wanted = dict.fromkeys(artists)
    spelled = [
        row["artist"]
        for row in conn.execute("SELECT DISTINCT artist FROM tracks")
        if fold(row["artist"]) in wanted
    ]
    rows = conn.execute(
        "SELECT min(id) AS id, artist, album, album_artist, compilation_effective, mb_artist_id"
        " FROM tracks WHERE artist IN (SELECT value FROM json_each(?))"
        " GROUP BY artist, album, album_artist, compilation_effective, mb_artist_id"
        " ORDER BY min(id)",
        (json.dumps(spelled),),
    ).fetchall()
    found: dict[str, _Artist] = {}
    for row in rows:
        name = fold(row["artist"]) or ""
        artist = found.setdefault(name, _Artist(row["id"], row["artist"]))
        if mbid := artist_id(row["mb_artist_id"]):
            artist.ids.add(mbid)
        by_them = not row["compilation_effective"] and fold(row["album_artist"]) in ("", name)
        if by_them and row["album"].strip():
            artist.albums.setdefault(_normal(row["album"]), row["album"])
    return {
        name: _query(found[name]) for name in wanted if name in found and len(found[name].ids) < 2
    }


def _query(artist: _Artist) -> TrackQuery:
    # The first ones, so that a new album changes nothing for an artist who has enough.
    album, *others = [*artist.albums.values()][:MOST_ALBUMS] or [""]
    return TrackQuery(
        track_id=artist.track_id,
        artist=artist.name,
        album=album,
        other_albums=tuple(others),
        mb_artist_id=next(iter(artist.ids), ""),
    )


@dataclass(frozen=True, slots=True)
class Known:
    related: dict[str, dict[str, float]]
    lacking: list[int]  # a track of each artist that nobody has asked about lately


def known(conn: sqlite3.Connection, artists: Iterable[str]) -> Known:
    """What the cache says about `artists`, which are folded names."""
    asked = queries(conn, artists)
    keys = {name: PROVIDER.cache_key(query) for name, query in asked.items()}
    answers = cached_answers(conn, PROVIDER.name, keys.values(), time.time())
    near: dict[str, dict[str, float]] = {}
    lacking: dict[str, int] = {}  # by key, since two names may be one artist
    for name, key in keys.items():
        answer = answers.get(key)
        if answer is None:
            lacking.setdefault(key, asked[name].track_id)
        elif isinstance(answer, Found) and isinstance(answer.value, SimilarPayload):
            near[name] = _folded(answer.value)
    return Known(near, list(lacking.values()))


def _folded(payload: SimilarPayload) -> dict[str, float]:
    """By folded name. Of two artists with one name, the less similar one counts."""
    values: dict[str, float] = {}
    for name, value in payload.artists:  # the best first
        values[fold(name) or ""] = value
        if not name.isascii():
            # MusicBrainz writes typographic apostrophes and hyphens, and tags often do not.
            values[_normal(name)] = value
    return values


def related(conn: sqlite3.Connection, artists: Iterable[str]) -> dict[str, dict[str, float]]:
    """For each of `artists` with an answer, the similar ones and how similar, from 0 to 1.

    All names are folded. It comes from the cache only. The caller heeds the switch.
    """
    return known(conn, artists).related
