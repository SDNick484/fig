"""The next songs come in under 300 ms with 15,000 tracks."""

import time

from fastapi.testclient import TestClient

from tests.factories import make_profile, make_track
from tests.smart.helpers import rules


def test_next_is_quick(client: TestClient) -> None:
    with client.app.state.db.write() as conn:  # type: ignore[attr-defined]
        profile = make_profile(conn)
        tracks = [make_track(conn, title=f"Été {n:05}", year=1960 + n % 60) for n in range(15_000)]
    headers = {"X-Fig-Profile": str(profile)}
    everything = rules(match="everything")
    # Text with accents is the slowest to fold, and it is tested and sorted here.
    text = rules(("title", "contains", "ete"), ("year", "greater", 1900))
    for name, raw in (("random", {**everything, "sort": "random"}), ("text", text)):
        reply = client.post("/api/smart", json={"name": name, "rules": raw}, headers=headers)
        url = f"/api/smart/{reply.json()['id']}/next"
        # The longest lists, and every match in one of them, so that both queries run.
        for upcoming, recent in ((tracks[:15], tracks[15:1015]), (tracks[1000:], tracks[:1000])):
            ask = {"count": 50, "upcoming": upcoming, "recent": recent}
            started = time.perf_counter()
            reply = client.post(url, json=ask, headers=headers)
            seconds = time.perf_counter() - started
            assert reply.status_code == 200, reply.text
            assert len(reply.json()["trackIds"]) == 50
            assert seconds < 0.3, f"{name}: {seconds:.3f} s"
