"""Browsing 15,000 tracks. Each call has its own test, so that they run side by side."""

import fcntl
import json
import os
import time
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database, migrate
from tests.collection.test_filter import STATS_TABLE
from tests.factories import make_profile, make_track

TRACKS = 15_000
ARTISTS = ["Sam", "The Éclairs", "An Echo", "Jordan", "Alex"]


def fill(db: Database) -> None:
    migrate(db)
    with db.write() as conn:
        conn.execute(STATS_TABLE)
        make_profile(conn)
        for i in range(TRACKS):
            album = i // 12
            make_track(
                conn,
                path=f"{album}/{i}.flac",
                title=f"Sông {i}",
                artist=f"{ARTISTS[album % 5]} {album % 400}",
                album=f"Álbum {album}",
                genre="Rock",  # one node that holds everything
                year=1960 + album % 60,
                track_no=i % 12 + 1,
                compilation_tag=album % 20 == 0,
            )


@pytest.fixture(scope="module")
def big(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One database for all the workers. The tests only read it."""
    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent
    folder, done = root / "big", root / "big.done"
    with (root / "big.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not done.exists():
            fill(Database(folder / "fig.db"))
            done.touch()
    return folder


@pytest.fixture
def reader(settings: Settings, big: Path) -> Iterator[TestClient]:
    with TestClient(create_app(replace(settings, data_dir=big))) as client:
        client.headers["X-Fig-Profile"] = "1"
        yield client


def timed(client: TestClient, url: str, group: str, path: list[str], text: str) -> dict:
    """The answer to a call that takes under a second.

    The other workers share the processor, so a slow try is made again, twice at most. What
    is measured is then the call and not its neighbors.
    """
    query = {"group": group, "path": json.dumps(path), "filter": text}
    taken = []
    while len(taken) < 3 and not (taken and taken[-1] < 1.0):
        start = time.perf_counter()
        response = client.get(url, params=query)
        taken.append(time.perf_counter() - start)
        assert response.status_code == 200
    assert taken[-1] < 1.0, f"{url} {query} took {taken} s"
    return response.json()


@pytest.mark.parametrize(
    ("group", "depth", "text"),
    [
        ("albumArtist,album", 0, ""),
        ("albumArtist,album", 1, ""),
        ("albumArtist,album", 2, ""),
        ("genre,artist,album", 1, ""),
        ("yearAlbum", 0, ""),
        ("album", 0, "s"),
        ("artist,album", 0, "son -alex year:>1970 -rating:>3"),
        # The worst case: every track in one answer.
        ("genre", 1, ""),
    ],
)
def test_browsing_is_quick(reader: TestClient, group: str, depth: int, text: str) -> None:
    path: list[str] = []
    for _ in range(depth):
        query = {"group": group, "path": json.dumps(path)}
        path.append(reader.get("/api/collection", params=query).json()["nodes"][0]["key"])
    found = timed(reader, "/api/collection", group, path, text)
    assert found.get("nodes") or found.get("tracks")


@pytest.mark.parametrize(
    ("group", "text"), [("albumArtist,album", ""), ("genre", ""), ("genre,artist,album", "s")]
)
def test_every_id_is_quick(reader: TestClient, group: str, text: str) -> None:
    assert timed(reader, "/api/collection/track-ids", group, [], text)["ids"]
