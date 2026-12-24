"""The three routes, through the whole app."""

import errno
import os
from collections.abc import Callable
from dataclasses import replace
from email.utils import formatdate
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.security.middleware import SecurityMiddleware
from fig.stream import respond
from fig.stream.files import OpenFile
from fig.stream.respond import BadRange, parse_range
from fig.stream.transcode import FAILED, Transcoder
from tests.factories import make_track
from tests.stream import conftest as files
from tests.stream.conftest import AddTrack, FakeFfmpeg, open_files, wait_for

EVERYTHING = ["mp3", "aac", "alac", "flac", "vorbis", "opus", "wav"]

type Prepare = Callable[..., dict[str, Any]]


@pytest.fixture
def prepare(client: TestClient) -> Prepare:
    def ask(
        track: int, playable: list[str] = EVERYTHING, quality: str = "auto", next: bool = False
    ) -> dict[str, Any]:
        body = {"playable": playable, "quality": quality, "next": next}
        response = client.post(f"/api/stream/{track}/prepare", json=body)
        assert response.status_code == 200, response.text
        result: dict[str, Any] = response.json()
        return result

    return ask


@pytest.fixture
def prepare_fully(prepare: Prepare) -> Prepare:
    """Poll, as a client does."""

    def poll(*args: Any, **options: Any) -> dict[str, Any]:
        answer: dict[str, Any] = {}

        def done() -> bool:
            answer.clear()
            answer.update(prepare(*args, **options))
            return bool(answer["status"] != "pending")

        wait_for(done, "the transcode")
        return answer

    return poll


def is_error(response: httpx.Response, status: int, code: str) -> bool:
    assert response.json()["error"]["code"] == code
    assert ".flac" not in response.text and "/music" not in response.text
    return response.status_code == status


# Prepare.


def test_an_original(
    prepare: Prepare, client: TestClient, add_track: AddTrack, settings: Settings
) -> None:
    track = add_track(files.FLAC)
    size = (settings.music_dir / files.FLAC).stat().st_size
    url = f"/api/stream/{track}/original"
    assert prepare(track) == {"status": "ready", "url": url, "mime": "audio/flac", "bytes": size}
    response = client.get(url)
    assert response.status_code == 200
    assert len(response.content) == size
    assert response.headers["content-type"] == "audio/flac"
    assert response.headers["cache-control"] == "private, max-age=3600"
    assert response.headers["accept-ranges"] == "bytes"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_a_transcode(
    prepare: Prepare,
    prepare_fully: Prepare,
    client: TestClient,
    add_track: AddTrack,
    transcoder: Transcoder,
) -> None:
    track = add_track(files.FLAC)
    url = f"/api/stream/{track}/aac-160"
    assert is_error(client.get(url), 404, "not_ready")
    assert transcoder._thread is None
    assert prepare(track, quality="smaller") == {"status": "pending", "retryAfterMs": 500}

    ready = prepare_fully(track, quality="smaller")
    response = client.get(url)
    assert ready == {
        "status": "ready", "url": url, "mime": "audio/mp4", "bytes": len(response.content)
    }  # fmt: skip
    assert response.status_code == 200
    assert response.content[4:8] == b"ftyp"
    assert response.headers["content-type"] == "audio/mp4"
    assert response.headers["cache-control"] == "private, max-age=3600"
    part = client.get(url, headers={"Range": "bytes=4-7"})
    assert (part.status_code, part.content) == (206, b"ftyp")


def test_the_retry_of_a_file_the_browser_could_not_decode(
    prepare: Prepare, prepare_fully: Prepare, add_track: AddTrack
) -> None:
    track = add_track(files.MP3)
    assert prepare(track)["url"].endswith("/original")
    without = [codec for codec in EVERYTHING if codec != "mp3"]
    assert prepare_fully(track, playable=without)["url"].endswith("/aac-160")


def test_a_changed_file_is_converted_again(
    prepare: Prepare,
    prepare_fully: Prepare,
    client: TestClient,
    add_track: AddTrack,
    settings: Settings,
) -> None:
    track = add_track(files.FLAC)
    first = prepare_fully(track, playable=[])
    path = settings.music_dir / files.FLAC
    os.utime(path, (1_000_000_000, 1_000_000_000))
    assert is_error(client.get(first["url"]), 404, "not_ready")
    assert prepare(track, playable=[])["status"] == "pending"
    assert prepare_fully(track, playable=[])["status"] == "ready"


def test_a_failed_transcode(
    prepare_fully: Prepare, prepare: Prepare, add_track: AddTrack, settings: Settings
) -> None:
    track = add_track(files.FLAC)
    path = settings.music_dir / files.FLAC
    path.write_bytes(b"not music")
    failed = {"status": "failed", "message": FAILED}
    assert prepare_fully(track, playable=[]) == failed
    assert prepare(track, playable=[]) == failed


def test_polling_does_not_touch_the_library(
    prepare: Prepare,
    add_track: AddTrack,
    ffmpeg: FakeFfmpeg,
    transcoder: Transcoder,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    track = add_track(files.FLAC)
    prepare(track, playable=[], next=True)
    ffmpeg.wait_for_start(1)

    def refuse(*args: object) -> OpenFile:
        raise AssertionError("opened a file of the library")

    monkeypatch.setattr("fig.api.stream.open_in_library", refuse)
    for _ in range(3):
        assert prepare(track, playable=[])["status"] == "pending"


def test_a_track_asked_for_by_hand_moves_up(
    prepare: Prepare, add_track: AddTrack, ffmpeg: FakeFfmpeg, transcoder: Transcoder
) -> None:
    tracks = [add_track(files.OGG, f"{n}.ogg") for n in range(4)]
    for track in tracks:
        prepare(track, playable=[], next=True)
        ffmpeg.wait_for_start(1)
    prepare(tracks[1], playable=[], next=False)
    ffmpeg.go()
    wait_for(lambda: len(ffmpeg.started()) == 4)
    assert ffmpeg.started() == ["0.ogg", "1.ogg", "3.ogg", "2.ogg"]


def test_auto_through_the_tunnel(
    prepare: Prepare, add_track: AddTrack, monkeypatch: pytest.MonkeyPatch
) -> None:
    lossless, small = add_track(files.FLAC), add_track(files.MP3)

    async def admit(self: object, scope: object) -> tuple[bool, str | None]:
        return True, "alex@example.com"

    assert prepare(lossless)["status"] == "ready"
    monkeypatch.setattr(SecurityMiddleware, "_admit", admit)
    assert prepare(lossless)["status"] == "pending"
    assert prepare(lossless, quality="original")["status"] == "ready"
    assert prepare(small)["url"].endswith("/original")


def test_a_malformed_prepare(client: TestClient, add_track: AddTrack) -> None:
    track = add_track()
    changes: list[dict[str, object]] = [
        {"quality": "best"}, {"playable": "mp3"}, {"playable": None}, {"next": "yes"},
        {"playable": ["mp3"] * 101}, {"playable": ["x" * 101]},
    ]  # fmt: skip
    for change in changes:
        body = {"playable": ["flac"], "quality": "auto", "next": False, **change}
        response = client.post(f"/api/stream/{track}/prepare", json=body)
        assert is_error(response, 400, "bad_request"), change


# Files that are not there, or not allowed.


def every_route(client: TestClient, track: object) -> list[httpx.Response]:
    body = {"playable": EVERYTHING, "quality": "original", "next": False}
    return [
        client.post(f"/api/stream/{track}/prepare", json=body),
        client.get(f"/api/stream/{track}/original"),
        client.get(f"/api/stream/{track}/aac-160"),
    ]


def test_no_such_track(client: TestClient) -> None:
    for track in ("999", "0", "-1", "abc", "9" * 40, "%2e%2e%2fsong.flac"):
        for response in every_route(client, track):
            assert response.status_code == 404
            assert set(response.json()) == {"error"}


def test_a_missing_file(client: TestClient, add_track: AddTrack, settings: Settings) -> None:
    track = add_track(files.FLAC)
    (settings.music_dir / files.FLAC).unlink()
    for response in every_route(client, track):
        assert is_error(response, 404, "file_missing")


def test_a_file_that_is_back_since_the_last_scan(client: TestClient, add_track: AddTrack) -> None:
    track = add_track(files.FLAC, missing_since=1)
    assert client.get(f"/api/stream/{track}/original").status_code == 200


def test_a_file_outside_the_library(client: TestClient, db: Database, settings: Settings) -> None:
    outside = settings.music_dir.parent
    (outside / "secret.flac").write_bytes(b"secret")
    (settings.music_dir / "link.flac").symlink_to(outside / "secret.flac")
    (settings.music_dir / "folder").symlink_to(outside)
    for path in ("link.flac", "../secret.flac", "folder/secret.flac"):
        with db.write() as conn:
            track = make_track(conn, path=path, codec="flac", container="flac")
        for response in every_route(client, track):
            assert is_error(response, 404, "file_missing")


def test_a_library_that_is_not_mounted(settings: Settings, add_track: AddTrack) -> None:
    track = add_track(files.FLAC)
    app = create_app(replace(settings, music_dir=settings.music_dir / "nowhere"))
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        for response in every_route(client, track):
            assert is_error(response, 503, "library_unavailable")


@pytest.mark.parametrize("name", ["-i.flac", "-dash.flac"])
def test_a_name_that_starts_with_a_dash(
    prepare_fully: Prepare, client: TestClient, add_track: AddTrack, name: str
) -> None:
    track = add_track(files.FLAC, name)
    for playable in (["flac"], []):
        ready = prepare_fully(track, playable=playable)
        assert len(client.get(ready["url"]).content) == ready["bytes"] > 0


def test_the_type_does_not_come_from_the_name(client: TestClient, add_track: AddTrack) -> None:
    track = add_track(files.FLAC, "page.html")
    response = client.get(f"/api/stream/{track}/original")
    assert response.headers["content-type"] == "audio/flac"


# Ranges.

DATA = bytes(range(256)) * 4  # 1024 bytes


@pytest.fixture
def url(settings: Settings, db: Database) -> str:
    (settings.music_dir / "song.mp3").write_bytes(DATA)
    with db.write() as conn:
        track = make_track(conn, path="song.mp3", codec="mp3", container="mp3")
    return f"/api/stream/{track}/original"


# Each test has one server for all of its cases, as starting one takes a while.
RANGES = {
    "bytes=0-1": (0, 1),  # how iOS begins
    "bytes=0-0": (0, 0),  # how the player asks if a file is still there
    "bytes=0-1023": (0, 1023),
    "bytes=100-299": (100, 299),
    "bytes=1000-": (1000, 1023),
    "bytes=0-": (0, 1023),
    "bytes=-24": (1000, 1023),
    "bytes=-5000": (0, 1023),
    "bytes=1000-99999999999999999999999": (1000, 1023),
    "Bytes = 1 - 2 ": (1, 2),
}
BAD_RANGES = [
    "bytes=1024-", "bytes=5000-6000", "bytes=-0", "bytes=5-2", "bytes=", "bytes=-", "bytes=a-b",
    "bytes=1", "bytes=--5", f"bytes={'9' * 5000}-",
]  # fmt: skip


def test_a_range(client: TestClient, url: str) -> None:
    for header, (first, last) in RANGES.items():
        response = client.get(url, headers={"Range": header})
        assert (header, response.status_code) == (header, 206)
        assert response.content == DATA[first : last + 1]
        assert response.headers["content-range"] == f"bytes {first}-{last}/1024"
        assert response.headers["content-length"] == str(last + 1 - first)
        assert response.headers["content-type"] == "audio/mpeg"
        assert response.headers["cache-control"] == "private, max-age=3600"


def test_a_bad_range(client: TestClient, url: str) -> None:
    for header in BAD_RANGES:
        response = client.get(url, headers={"Range": header})
        assert (header, response.status_code) == (header, 416)
        assert is_error(response, 416, "bad_range")
        assert response.headers["content-range"] == "bytes */1024"


def test_several_ranges_and_other_units_get_the_whole_file(client: TestClient, url: str) -> None:
    for header in ("bytes=0-1,5-6", "lines=0-1", "bytes"):
        response = client.get(url, headers={"Range": header})
        assert (header, response.status_code) == (header, 200)
        assert response.content == DATA
        assert "content-range" not in response.headers


def test_two_range_headers_are_several_ranges(client: TestClient, url: str) -> None:
    response = client.get(url, headers=[("Range", "bytes=0-1"), ("Range", "bytes=5-6")])
    assert (response.status_code, len(response.content)) == (200, 1024)


def test_if_range(client: TestClient, url: str, settings: Settings) -> None:
    whole = client.get(url)

    def status(version: str) -> int:
        return client.get(url, headers={"Range": "bytes=0-1", "If-Range": version}).status_code

    etag, modified = whole.headers["etag"], whole.headers["last-modified"]
    assert etag.startswith('"')
    assert (status(etag), status(modified)) == (206, 206)
    assert (status(f"W/{etag}"), status('"other"'), status(formatdate(0, usegmt=True))) == (
        200, 200, 200
    )  # fmt: skip
    os.utime(settings.music_dir / "song.mp3", (1_000_000_000, 1_000_000_000))
    assert (status(etag), status(modified)) == (200, 200)


def test_head(client: TestClient, url: str) -> None:
    whole = client.get(url)
    for headers in ({}, {"Range": "bytes=0-1"}):
        response = client.head(url, headers=headers)
        assert (response.status_code, response.content) == (200, b"")
        assert dict(response.headers) == dict(whole.headers)


def test_an_empty_file(client: TestClient, url: str, settings: Settings, prepare: Prepare) -> None:
    (settings.music_dir / "song.mp3").write_bytes(b"")
    response = client.get(url)
    assert (response.status_code, response.content) == (200, b"")
    assert response.headers["content-length"] == "0"
    assert client.head(url).headers["content-length"] == "0"
    response = client.get(url, headers={"Range": "bytes=0-0"})
    assert is_error(response, 416, "bad_range")
    assert response.headers["content-range"] == "bytes */0"
    assert prepare(int(url.split("/")[3]))["status"] == "failed"


def test_parse_range_of_an_empty_file() -> None:
    for header in ("bytes=0-", "bytes=-1", "bytes=0-0"):
        with pytest.raises(BadRange):
            parse_range(header, 0)


# Files and threads.


def test_pieces(client: TestClient, url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    for size in (1, 100, 1000, 1023, 1024):
        monkeypatch.setattr(respond, "CHUNK", size)
        assert client.get(url).content == DATA
        assert client.get(url, headers={"Range": "bytes=10-709"}).content == DATA[10:710]


def test_every_answer_closes_its_file(client: TestClient, url: str, settings: Settings) -> None:
    for headers in ({}, {"Range": "bytes=0-1"}, {"Range": "bytes=9999-"}):
        client.get(url, headers=headers)
        client.head(url, headers=headers)
    assert open_files(settings.music_dir) == []


def test_a_file_that_cannot_be_read(
    client: TestClient, url: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The player asks for one byte to tell a broken file from a broken share."""

    def fail(self: OpenFile, length: int, offset: int) -> bytes:
        raise OSError(errno.EIO, "Input/output error")

    monkeypatch.setattr(OpenFile, "read", fail)
    response = client.get(url, headers={"Range": "bytes=0-0"})
    assert is_error(response, 503, "library_unavailable")
    assert open_files(settings.music_dir) == []


def test_a_file_that_becomes_shorter_cuts_the_connection(
    client: TestClient, url: str, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(respond, "CHUNK", 1000)
    read = OpenFile.read
    monkeypatch.setattr(
        OpenFile, "read", lambda self, length, offset: b"" if offset else read(self, length, 0)
    )
    with pytest.raises(OSError, match="became shorter"):
        client.get(url)
    assert open_files(settings.music_dir) == []


# The app.


def test_what_is_left_at_startup_and_at_the_end(
    settings: Settings, db: Database, add_track: AddTrack, ffmpeg: FakeFfmpeg
) -> None:
    folder = settings.data_dir / "transcodes"
    folder.mkdir()
    (folder / "1-2-3.m4a.part").write_bytes(b"cut off")
    app: FastAPI = create_app(settings)
    assert list(folder.iterdir()) == []

    track = add_track(files.FLAC)
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        body = {"playable": [], "quality": "auto", "next": False}
        client.post(f"/api/stream/{track}/prepare", json=body)
        ffmpeg.wait_for_start(1)
    assert app.state.transcoder._thread is None
    assert list(folder.iterdir()) == []


def test_the_limit_comes_from_the_settings(settings: Settings) -> None:
    app = create_app(replace(settings, transcode_cache_mb=3))
    assert app.state.transcoder.cache._limit == 3 * 1024 * 1024
