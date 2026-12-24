"""The job that looks at each album, the list of albums, and the routes."""

import asyncio
import os
import time
from collections.abc import Iterator
from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from shutil import rmtree
from typing import Any

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from starlette.types import Message

from fig.app import create_app
from fig.config import Settings
from fig.covers import albums, local
from fig.covers.albums import KIND, run_check
from fig.covers.store import MOST_BYTES, CoverStore
from fig.db import Database
from fig.jobs.queue import JobQueue
from fig.jobs.registry import load_handlers
from fig.jobs.worker import JobContext, RetryLater
from fig.library.after_scan import AFTER_SCAN
from fig.locks import exclusive
from tests.covers.images import BLUE, GREEN, picture
from tests.factories import make_track

ONE = picture(BLUE)
HASH = sha256(ONE).hexdigest()


@pytest.fixture
def ctx(db: Database, settings: Settings) -> JobContext:
    return JobContext(db, settings)


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    seen: list[str] = []
    original = local._read_image

    def counted(path: Path) -> bytes:
        seen.append(str(path.relative_to(path.parents[1])))
        return original(path)

    monkeypatch.setattr(local, "_read_image", counted)
    return seen


def song(db: Database, music: Path, path: str, **columns: object) -> int:
    file = music / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"audio")
    with db.write() as conn:
        return make_track(conn, path=path, **{"album": "Record", "artist": "Band", **columns})


def listing(client: TestClient, **params: object) -> dict[str, Any]:
    response = client.get("/api/cover-albums", params=params)  # type: ignore[arg-type]
    assert response.status_code == 200, response.text
    result: dict[str, Any] = response.json()
    return result


def names(client: TestClient, **params: object) -> list[str]:
    return [album["album"] for album in listing(client, **params)["albums"]]


# The job.


def test_the_job_runs_after_each_scan_at_the_lowest_priority() -> None:
    assert KIND in AFTER_SCAN  # the scanner adds these with priority 0
    assert load_handlers()[KIND] is run_check


def test_one_song_of_each_album_is_looked_at_and_files_are_read_only_after_a_change(
    ctx: JobContext, settings: Settings, reads: list[str]
) -> None:
    music = settings.music_dir
    first = song(ctx.db, music, "a/1.flac", track_no=1)
    song(ctx.db, music, "a/2.flac", track_no=2)
    other = song(ctx.db, music, "b/1.flac", album="Other")
    song(ctx.db, music, "c/1.flac", album="")
    (music / "a/cover.png").write_bytes(ONE)

    def seen() -> dict[int, str | None]:
        with ctx.db.read() as conn:
            return {row["track_id"]: row["hash"] for row in conn.execute("SELECT * FROM covers")}

    run_check(ctx, "")
    assert seen() == {first: HASH, other: None}
    assert reads == ["a/cover.png"]
    run_check(ctx, "")
    assert reads == ["a/cover.png"]
    (music / "b/cover.png").write_bytes(ONE)
    run_check(ctx, "")
    assert reads == ["a/cover.png", "b/cover.png"]
    assert seen() == {first: HASH, other: HASH}


def test_the_job_rebuilds_covers_that_were_deleted(ctx: JobContext, settings: Settings) -> None:
    song(ctx.db, settings.music_dir, "a/1.flac")
    (settings.music_dir / "a/cover.png").write_bytes(ONE)
    run_check(ctx, "")
    rmtree(settings.data_dir / "covers")
    run_check(ctx, "")
    assert CoverStore(settings.data_dir / "covers", settings.music_dir).has(HASH)


def test_long_work_goes_on_in_a_new_job_that_gets_further(
    ctx: JobContext, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    for i in range(3):
        song(ctx.db, settings.music_dir, f"{i}/1.flac", album=f"Record {i}")
    monkeypatch.setattr(albums, "PART_SECONDS", -1.0)
    queue = JobQueue(ctx.db)
    queue.add(KIND, "")
    parts = 0
    while (job := queue.claim()) is not None:
        run_check(ctx, job.key)
        queue.finish(job)
        parts += 1
        with ctx.db.read() as conn:
            assert conn.execute("SELECT count(*) FROM covers").fetchone()[0] == parts
    assert parts == 3


def test_a_library_that_is_away_is_waited_for(ctx: JobContext, settings: Settings) -> None:
    run_check(ctx, "")  # no albums, so nothing to wait for
    song(ctx.db, settings.music_dir, "a/1.flac")
    rmtree(settings.music_dir / "a")
    with pytest.raises(RetryLater):
        run_check(ctx, "")


# The list.


@pytest.fixture
def online(settings: Settings) -> Iterator[TestClient]:
    """Providers are on, and no worker runs, so a job that is added stays to be seen."""
    app = create_app(replace(settings, providers_enabled=True))
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        yield client


def test_the_list(online: TestClient, db: Database, ctx: JobContext, settings: Settings) -> None:
    music = settings.music_dir
    folder = song(db, music, "a/1.flac", album="Folder", track_no=1, year=1990)
    song(db, music, "a/2.flac", album="Folder", track_no=2, year=1991)
    chosen = song(db, music, "b/1.flac", album="Chosen")
    fetched = song(db, music, "c/1.flac", album="Fetched")
    none = song(db, music, "d/1.flac", album="Plain")
    song(db, music, "e/1.flac", album="")
    song(db, music, "f/1.flac", album="Gone", missing_since=5)
    (music / "a/cover.png").write_bytes(ONE)
    run_check(ctx, "")
    with db.write() as conn:
        local.set_cover(conn, fetched, HASH, "coverartarchive")
    assert online.put(f"/api/albums/{chosen}/cover", content=ONE).json() == {"hash": HASH}

    found = listing(online)
    assert found["checking"] is False
    assert found["albums"][2] == {
        "trackId": folder,
        "album": "Folder",
        "albumArtist": "Band",
        "year": 1991,
        "trackCount": 2,
        "hash": HASH,
        "source": "folder",
    }
    assert [(a["trackId"], a["source"], a["hash"]) for a in found["albums"]] == [
        (chosen, "chosen", HASH),
        (fetched, "fetched", HASH),
        (folder, "folder", HASH),
        (none, None, None),
    ]
    assert names(online, missing=1) == ["Plain"]
    assert names(online, missing=0) == ["Chosen", "Fetched", "Folder", "Plain"]
    with db.read() as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0


def test_the_filter_wants_every_word_in_the_album_or_its_artist(
    client: TestClient, db: Database, settings: Settings
) -> None:
    for i, (artist, album) in enumerate(
        [("The Éclairs", "First Light"), ("The Éclairs", "Second"), ("Sam", "First Light")]
    ):
        song(db, settings.music_dir, f"{i}/1.flac", artist=artist, album=album)
    assert names(client, filter="eclairs LIGHT") == ["First Light"]
    assert len(names(client, filter="light")) == 2
    assert names(client, filter="100%") == []
    assert len(names(client, filter="  ")) == 3


def test_checking_while_the_job_has_work(
    client: TestClient, db: Database, ctx: JobContext, settings: Settings
) -> None:
    track = song(db, settings.music_dir, "a/1.flac")
    assert listing(client)["checking"] is False  # no job, so nobody will look
    assert names(client, missing=1) == ["Record"]
    queue = JobQueue(db)
    queue.add(KIND, "")
    found = listing(client, missing=1)
    assert found == {"checking": True, "albums": []}  # nobody knows yet that it lacks one
    assert names(client) == ["Record"]

    run_check(ctx, "")
    found = listing(client, missing=1)
    assert found["checking"] is False  # the job still runs, but every album has been looked at
    assert len(found["albums"]) == 1

    with db.write() as conn:
        conn.execute("UPDATE tracks SET content_key = 'other' WHERE id = ?", (track,))
    assert listing(client)["checking"] is True
    client.put(f"/api/albums/{track}/cover", content=ONE)
    assert listing(client)["checking"] is False  # a chosen cover needs no look


def test_15000_tracks_are_listed_quickly(client: TestClient, db: Database) -> None:
    with db.write() as conn:
        make_track(conn)
        conn.execute(
            "WITH RECURSIVE n(i) AS (SELECT 0 UNION ALL SELECT i + 1 FROM n WHERE i < 14999)"
            " INSERT INTO tracks (path, size, mtime_ns, added_at, content_key, title, album,"
            "  artist, effective_album_artist, track_no, compilation_effective)"
            " SELECT i || '.mp3', 1, 1, 1, i, 'Song ' || i, 'Album ' || (i / 10),"
            "  'Árt ' || (i / 40), 'Árt ' || (i / 40), i % 10, i / 10 % 20 = 0 FROM n"
        )
        conn.execute(
            "INSERT INTO covers (track_id, hash, source) SELECT id, 'x', 'folder' FROM tracks"
        )
        conn.execute("INSERT INTO chosen_covers SELECT id, 'y', id FROM tracks WHERE id % 3 = 0")
        conn.execute("INSERT INTO jobs (kind, key, priority) VALUES (?, '', 0)", (KIND,))
    taken = []
    # The other tests share the processor, so a slow try is made again.
    while len(taken) < 5 and not (taken and taken[-1] < 0.3):
        start = time.perf_counter()
        found = client.get("/api/cover-albums")
        taken.append(time.perf_counter() - start)
    assert len(found.json()["albums"]) == 1500
    assert taken[-1] < 0.3, taken


# Choosing.


def test_choosing_and_going_back(client: TestClient, db: Database, settings: Settings) -> None:
    music = settings.music_dir
    first = song(db, music, "a/1.flac", track_no=1)
    second = song(db, music, "a/2.flac", track_no=2)
    (music / "a/cover.png").write_bytes(picture(GREEN))
    automatic = client.get(f"/api/covers/{first}?size=64").headers["etag"]
    reply = client.put(f"/api/albums/{second}/cover", content=ONE)
    assert (reply.status_code, reply.json()) == (200, {"hash": HASH})
    for track in (first, second):
        cover = client.get(f"/api/covers/{track}?size=64", headers={"If-None-Match": automatic})
        assert cover.status_code == 200
        assert cover.headers["etag"] == f'"{HASH}-64"'
    reply = client.delete(f"/api/albums/{second}/cover")
    assert reply.status_code == 200
    assert f'"{reply.json()["hash"]}-64"' == automatic
    assert not list((settings.data_dir / "chosen-covers").iterdir())

    (music / "a/cover.png").unlink()
    assert client.delete(f"/api/albums/{second}/cover").json() == {"hash": None}


def test_unknown_tracks_and_bad_images(
    client: TestClient, db: Database, settings: Settings
) -> None:
    assert client.put("/api/albums/99/cover", content=ONE).status_code == 404
    assert client.delete("/api/albums/99/cover").status_code == 404
    track = song(db, settings.music_dir, "a/1.flac")
    for data in (b"", b"text", ONE[:50], picture(0, (8000, 6300), mode="1")):
        reply = client.put(f"/api/albums/{track}/cover", content=data)
        assert (reply.status_code, reply.json()["error"]["code"]) == (400, "bad_image")
    assert not (settings.data_dir / "chosen-covers").exists()


def test_an_upload_while_other_images_are_decoded(
    client: TestClient, db: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = song(db, settings.music_dir, "a/1.flac")
    monkeypatch.setattr("fig.covers.store.DECODE_WAIT", 0.0)
    with exclusive(settings.data_dir / "locks" / "decoding.lock", 1.0):
        reply = client.put(f"/api/albums/{track}/cover", content=ONE)
    assert (reply.status_code, reply.json()["error"]["code"]) == (503, "busy")
    assert client.put(f"/api/albums/{track}/cover", content=ONE).json() == {"hash": HASH}


def test_an_upload_over_30_mb_is_refused_while_it_is_read(
    client: TestClient, db: Database, settings: Settings
) -> None:
    track = song(db, settings.music_dir, "a/1.flac")
    chunk = b"x" * 2**20
    given = 0
    sent: list[Message] = []

    async def receive() -> Message:
        nonlocal given
        given += 1
        assert given < 100
        return {"type": "http.request", "body": chunk, "more_body": True}

    async def send(message: Message) -> None:
        sent.append(message)

    url = f"/api/albums/{track}/cover"
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": url,
        "raw_path": url.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(b"host", b"testserver"), (b"x-requested-with", b"XMLHttpRequest")],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(client.app(scope, receive, send))
    assert sent[0]["status"] == 413
    assert given == MOST_BYTES // len(chunk) + 1

    reply = client.put(url, content=b"", headers={"Content-Length": str(MOST_BYTES + 1)})
    assert reply.status_code == 413
    assert reply.json()["error"]["message"] == "The image is larger than 30 MB"


# A cover by its hash.


def test_a_cover_by_its_hash(online: TestClient, db: Database, settings: Settings) -> None:
    track = song(db, settings.music_dir, "a/1.flac")
    url = f"/api/covers/by-hash/{HASH}"
    reply = online.get(f"{url}?size=64")
    assert reply.status_code == 404
    assert reply.headers["cache-control"] == "no-store"
    online.put(f"/api/albums/{track}/cover", content=ONE)
    rmtree(settings.data_dir / "covers")
    reply = online.get(f"{url}?size=64")
    assert reply.status_code == 200
    assert reply.headers["content-type"] == "image/jpeg"
    assert Image.open(BytesIO(reply.content)).size == (64, 64)
    etag = reply.headers["etag"]
    assert online.get(f"{url}?size=64", headers={"If-None-Match": etag}).status_code == 304
    assert online.get(f"{url}?size=65").status_code == 400
    for bad in ("x", HASH.upper(), HASH + "0", f"..%2F{HASH[:61]}"):
        assert online.get(f"/api/covers/by-hash/{bad}?size=64").status_code in (400, 404)
    with db.read() as conn:
        assert conn.execute("SELECT count(*) FROM jobs").fetchone()[0] == 0
    assert os.listdir(settings.data_dir / "chosen-covers") == [HASH]
