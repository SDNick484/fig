"""Spec 11: a level opens in under 300 ms with 15,000 tracks."""

import time

from fastapi import FastAPI
from fastapi.testclient import TestClient

from tests.factories import make_profile, make_track


def test_context_calls_are_quick(client: TestClient, app: FastAPI) -> None:
    with app.state.db.write() as conn:
        profile = make_profile(conn)
        tracks = [
            make_track(
                conn,
                # One artist with 1,500 tracks, and compilations as large as usual.
                artist="Big" if n % 10 == 0 else f"Artist {n % 300}",
                album=f"Album {n // 12}",
                compilation_detected=n // 12 % 20 == 0,
                year=1960 + n % 60,
                added_at=n,
            )
            for n in range(15_000)
        ]
        conn.executemany(
            "INSERT INTO stats (profile_id, track_id, play_count, score, last_played)"
            " VALUES (?, ?, 1, ?, ?)",
            [(profile, track, track % 100, track) for track in tracks[::3]],
        )
    headers = {"X-Fig-Profile": str(profile)}
    # Tracks by the large artist, on a compilation and not, and one by a small one.
    for path in ("home", tracks[0], tracks[20], tracks[13]):
        started = time.perf_counter()
        response = client.get(f"/api/context/{path}", headers=headers)
        seconds = time.perf_counter() - started
        assert response.status_code == 200
        assert any(response.json().values())
        assert seconds < 0.3, f"{path}: {seconds:.3f} s"
