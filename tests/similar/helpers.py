"""What the tests of similar songs share."""

import itertools
from typing import Any

import numpy as np

from fig.db import Database
from fig.similar.load import load_library, load_listener
from fig.similar.score import Matches, Picked, Related, Wanted, pick
from tests.factories import make_profile, make_track

NOW = 1_800_000_000
DAY = 86_400


class World:
    """A library in a database, and Alex, who listens to it."""

    def __init__(self, db: Database) -> None:
        self.db = db
        self.events = 0
        self.artists = itertools.count(1)
        with db.write() as conn:
            self.profile = make_profile(conn, "Alex")

    def track(self, **columns: object) -> int:
        with self.db.write() as conn:
            return make_track(conn, **columns)

    def tracks(self, count: int, **columns: object) -> list[int]:
        """Songs by an artist each, unless `columns` names one."""
        with self.db.write() as conn:
            return [
                make_track(conn, **{"artist": f"Artist {next(self.artists)}", **columns})
                for _ in range(count)
            ]

    def stats(self, track_id: int, profile: int | None = None, **columns: object) -> None:
        row = {"profile_id": profile or self.profile, "track_id": track_id, **columns}
        with self.db.write() as conn:
            conn.execute(
                f"INSERT INTO stats ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",  # noqa: S608
                list(row.values()),
            )

    def playlist(self, tracks: list[int], profile: int | None = None) -> None:
        who = profile or self.profile
        with self.db.write() as conn:
            new = conn.execute(
                "INSERT INTO playlists (profile_id, name, position, kind, created_at, updated_at)"
                " VALUES (?, 'Mix', 0, 'static', 0, 0)",
                (who,),
            ).lastrowid
            conn.executemany(
                "INSERT INTO playlist_items VALUES (?, ?, ?)",
                [(new, place, track) for place, track in enumerate(tracks)],
            )

    def play(self, track_id: int, at: int, profile: int | None = None, kind: str = "play") -> None:
        self.events += 1
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO plays (profile_id, event_id, track_id, kind, fraction, at)"
                " VALUES (?, ?, ?, ?, 1.0, ?)",
                (profile or self.profile, f"event-{self.events}", track_id, kind, at),
            )

    def sound(self, track_id: int, *values: float, key: str | None = None) -> None:
        """Moodbar features that begin with `values`. No values: a moodbar without any."""
        features = np.array([*values, *[0.0] * (16 - len(values))], dtype="<f4").tobytes()
        with self.db.write() as conn:
            conn.execute(
                "INSERT INTO moodbars (track_id, content_key, data, features)"
                " SELECT id, coalesce(?, content_key), x'', ? FROM tracks WHERE id = ?",
                (key, features if values else b"", track_id),
            )

    def pick(
        self,
        seeds: list[int],
        count: int = 15,
        *,
        related: Related | None = None,
        now: int = NOW,
        seed: int | None = 1,
        profile: int | None = None,
        **lists: Any,
    ) -> list[Picked]:
        with self.db.read() as conn:
            library = load_library(conn)
            listener = load_listener(conn, library, profile or self.profile)
        wanted = Wanted(count, seeds, **lists)
        return pick(library, listener, wanted, related=related or {}, now=now, seed=seed)

    def ids(self, *args: Any, **options: Any) -> list[int]:
        return [picked.track_id for picked in self.pick(*args, **options)]

    def points(self, seeds: list[int], *tracks: int, related: Related | None = None) -> list[float]:
        """The mean of the best matches of each of `tracks`, before taste and the rest."""
        with self.db.read() as conn:
            library = load_library(conn)
            listener = load_listener(conn, library, self.profile)
        matches = Matches(library, listener, np.unique(library.positions(seeds)), related or {})
        every, _ = matches.best(np.arange(len(library.ids)), np.random.default_rng(1))
        return [float(every[place]) for place in library.positions(tracks)]
