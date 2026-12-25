"""Read what score.py compares.

The tags and moodbars are the same for everyone, and are kept in memory between requests.
What a listener has done is read each time, and never kept.
"""

import sqlite3
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from itertools import chain

import numpy as np

from fig.moodbar.features import COUNT
from fig.similar.score import Bools, Floats, Ints, Library, Listener, rarity
from fig.text import fold

# Moodbars are built between scans, and nothing cheap tells when. They count for little.
SOUND_SECONDS = 600.0

type _State = tuple[object, ...]


class LibraryCache:
    """The library as it was last read, for one database and all its listeners."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        self._library: Library | None = None
        self._state: _State = ()
        self._sound_at = 0.0

    def get(self, conn: sqlite3.Connection) -> Library:
        """The library as `conn` sees it. It is read again after a scan changed anything."""
        with self._lock:  # one reader, so that two requests do not both hold a new one
            state = _state(conn)
            now = self._clock()
            if self._library is None or state != self._state:
                self._library = None  # not two of them in memory
                self._library = load_library(conn)
                self._state, self._sound_at = state, now
            elif now - self._sound_at >= SOUND_SECONDS:
                sound, known = _load_sound(conn, self._library.ids)
                self._library = replace(self._library, sound=sound, has_sound=known)
                self._sound_at = now
            return self._library


def _state(conn: sqlite3.Connection) -> _State:
    """What differs after every write of a scan. Only scans change tracks.

    A scan counts in `scans` what it stored in the same transaction. The one exception is a
    damaged file in place of a missing one, which the number of missing tracks tells.
    """
    scans = conn.execute(
        "SELECT id, state, added, changed, moved, missing FROM scans ORDER BY id"
    ).fetchall()
    tracks = conn.execute("SELECT count(*), count(missing_since) FROM tracks").fetchone()
    return (*tracks, *(tuple(scan) for scan in scans))


def load_library(conn: sqlite3.Connection) -> Library:
    """All tracks, also the missing ones, which can still be starting songs."""
    ids: list[int] = []
    missing: list[bool] = []
    song: list[int] = []
    artist: list[int] = []
    year: list[int] = []
    genre_set: list[int] = []
    songs: dict[object, int] = {}
    artists: dict[str, int] = {"": 0}
    artist_names = [""]
    genres: dict[str, int] = {}
    genre_names: list[str] = []
    genre_sets: dict[tuple[int, ...], int] = {(): 0}
    read_genres: dict[tuple[str, str], int] = {}

    rows = conn.execute(
        "SELECT id, missing_since IS NOT NULL AS missing, artist, title, genre, genres,"
        " effective_original_year AS year FROM tracks ORDER BY id"
    )
    for row in rows:
        ids.append(row["id"])
        missing.append(bool(row["missing"]))
        # A year that is not one, as 0, is unknown.
        year.append(row["year"] if 0 < (row["year"] or 0) < 10_000 else 0)

        name, title = fold(row["artist"]) or "", fold(row["title"]) or ""
        place = artists.setdefault(name, len(artists))
        if place == len(artist_names):
            artist_names.append(row["artist"])
        artist.append(place)
        # Without both of them, nothing says that two tracks are the same song.
        same = (place, title) if name and title else row["id"]
        song.append(songs.setdefault(same, len(songs)))

        tagged = (row["genre"], row["genres"])
        if tagged not in read_genres:
            found: set[int] = set()
            for text in "; ".join(tagged).split(";"):
                if key := fold(text.strip()):
                    found.add(genres.setdefault(key, len(genres)))
                    if len(genres) > len(genre_names):
                        genre_names.append(text.strip())
            read_genres[tagged] = genre_sets.setdefault(tuple(sorted(found)), len(genre_sets))
        genre_set.append(read_genres[tagged])

    here = ~np.array(missing, dtype=np.bool_)
    in_set = np.bincount(np.array(genre_set, dtype=np.int64)[here], minlength=len(genre_sets))
    songs_with = np.zeros(len(genres), dtype=np.int64)
    for members, number in zip(genre_sets, in_set.tolist(), strict=True):
        songs_with[list(members)] += number

    places = np.array(ids, dtype=np.int64)
    sound, has_sound = _load_sound(conn, places)
    return Library(
        ids=places,
        missing=~here,
        song=np.array(song, dtype=np.int64),
        artist=np.array(artist, dtype=np.int64),
        year=np.array(year, dtype=np.int32),
        genre_set=np.array(genre_set, dtype=np.int64),
        sound=sound,
        has_sound=has_sound,
        artists=list(artists),
        artist_places=artists,
        artist_names=artist_names,
        genre_sets=list(genre_sets),
        genre_names=genre_names,
        rarity=rarity(songs_with, int(here.sum())),
    )


def _load_sound(conn: sqlite3.Connection, ids: Ints) -> tuple[Floats, Bools]:
    """The moodbar features of the tracks `ids`, standardized, and which ones have any."""
    sound = np.zeros((len(ids), COUNT), dtype=np.float32)
    known = np.zeros(len(ids), dtype=np.bool_)
    rows = conn.execute(
        "SELECT t.id, m.features FROM tracks t"
        " JOIN moodbars m ON m.track_id = t.id AND m.content_key = t.content_key"
        " WHERE length(m.features) = ? ORDER BY t.id",
        (COUNT * 4,),
    ).fetchall()
    if rows:
        values = np.frombuffer(b"".join(row["features"] for row in rows), dtype="<f4")
        table = values.reshape(-1, COUNT).astype(np.float64)
        spread = table.std(axis=0)
        # Equal values have a spread that is not quite 0.
        spread[spread < 1e-6] = np.inf
        at = np.searchsorted(ids, np.array([row["id"] for row in rows]))
        sound[at] = (table - table.mean(axis=0)) / spread
        known[at] = True
    return sound, known


def load_listener(conn: sqlite3.Connection, library: Library, profile_id: int) -> Listener:
    """The ratings, scores, saved playlists, and plays of one profile."""
    count = len(library.ids)
    rating = np.full(count, np.nan, dtype=np.float32)
    score = np.full(count, np.nan, dtype=np.float32)
    last_played = np.zeros(count, dtype=np.int64)
    stats = conn.execute(
        "SELECT track_id, rating, score, last_played FROM stats WHERE profile_id = ?",
        (profile_id,),
    ).fetchall()
    if stats:
        at = np.searchsorted(library.ids, np.array([row["track_id"] for row in stats]))
        rating[at] = np.array([row["rating"] for row in stats], dtype=np.float32)
        score[at] = np.array([row["score"] for row in stats], dtype=np.float32)
        last_played[at] = [row["last_played"] or 0 for row in stats]

    # Smart playlists have no items.
    items = _numbers(
        conn.execute(
            "SELECT i.playlist_id, i.track_id FROM playlists p"
            " JOIN playlist_items i ON i.playlist_id = p.id WHERE p.profile_id = ?"
            " ORDER BY i.playlist_id",
            (profile_id,),
        )
    )
    ends = np.flatnonzero(np.diff(items[:, 0])) + 1
    playlists = np.split(np.searchsorted(library.ids, items[:, 1]), ends)

    # The + keeps SQLite from the index, which has only the profile and an event's id. Going
    # through it to nearly every row takes twice as long.
    plays = _numbers(
        conn.execute(
            "SELECT track_id, at FROM plays WHERE +profile_id = ? AND kind = 'play'", (profile_id,)
        )
    )
    plays = plays[np.argsort(plays[:, 1], kind="stable")]
    return Listener(
        rating=rating,
        score=score,
        last_played=last_played,
        playlists=playlists,
        play_song=np.searchsorted(library.ids, plays[:, 0]),
        play_at=plays[:, 1],
    )


def _numbers(rows: sqlite3.Cursor) -> Ints:
    """Rows of two whole numbers as an array."""
    return np.fromiter(chain.from_iterable(rows), dtype=np.int64).reshape(-1, 2)
