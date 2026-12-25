"""Picks come in under 300 ms with 15,000 tracks and 100 starting songs."""

import random
from functools import partial

import numpy as np
from fastapi.testclient import TestClient

from tests.factories import make_profile, make_track
from tests.timing import quick


def test_next_is_quick(client: TestClient) -> None:
    dice = random.Random(1)
    with client.app.state.db.write() as conn:  # type: ignore[attr-defined]
        profile = make_profile(conn)
        tracks = [
            make_track(
                conn,
                title=f"Été {n:05}",
                artist=f"Bänd {dice.randrange(1500)}",
                genre=f"Genre {dice.randrange(30)}",
                year=1960 + n % 60,
            )
            for n in range(15_000)
        ]
        noise = np.random.default_rng(1)
        conn.executemany(
            "INSERT INTO moodbars (track_id, content_key, features)"
            " SELECT id, content_key, ? FROM tracks WHERE id = ?",
            [(noise.random(16, dtype="<f4").tobytes(), track) for track in tracks],
        )
        conn.executemany(
            "INSERT INTO stats (profile_id, track_id, rating, score) VALUES (?, ?, ?, 60)",
            [(profile, track, dice.randint(3, 10)) for track in tracks[::3]],
        )
        # A song every 4 minutes, so that each play is near 15 others.
        conn.executemany(
            "INSERT INTO plays (profile_id, event_id, track_id, kind, fraction, at)"
            " VALUES (?, ?, ?, 'play', 1, ?)",
            [(profile, f"event-{n}", dice.choice(tracks), n * 240) for n in range(20_000)],
        )
        conn.execute(
            "INSERT INTO playlists (id, profile_id, name, position, kind, created_at, updated_at)"
            " VALUES (1, ?, 'Mix', 0, 'static', 0, 0)",
            (profile,),
        )
        conn.executemany(
            "INSERT INTO playlist_items VALUES (1, ?, ?)", list(enumerate(tracks[::20]))
        )
    headers = {"X-Fig-Profile": str(profile)}
    ask = {
        "count": 15,
        "seeds": dice.sample(tracks, 100),
        "upcoming": tracks[:15],
        "recent": tracks[1000:2000],
        "skipped": tracks[2000:2100],
    }
    call = partial(client.post, "/api/similar/next", json=ask, headers=headers)
    reply = quick(call, 0.3, "similar songs")
    assert reply.status_code == 200, reply.text
    assert len(reply.json()["trackIds"]) == 15
