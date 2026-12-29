import asyncio
import shutil
import subprocess
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from itertools import islice
from pathlib import Path

import numpy as np
import pytest
from fastapi.testclient import TestClient

from fig.api import lab_live
from fig.api.lab_live import BURST_SECONDS, LOOP_SECONDS, MADE_UP_LENGTH, SOUNDS, LiveRequest
from fig.config import Settings

TYPES = {"live.mp3": "audio/mpeg", "live.aac": "audio/aac"}


@pytest.fixture(autouse=True)
def _no_requests_yet() -> Iterator[None]:
    lab_live._requests.clear()
    lab_live._begun.clear()
    yield
    lab_live._requests.clear()
    lab_live._begun.clear()


@pytest.fixture(scope="module")
def sounds(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Both sounds, made once for all the tests here."""
    data = tmp_path_factory.mktemp("sounds")
    with ThreadPoolExecutor() as pool:
        list(pool.map(lambda name: lab_live._loop(data, name), SOUNDS))
    return data / "cache" / "lab"


@pytest.fixture
def ready(settings: Settings, sounds: Path) -> None:
    shutil.copytree(sounds, settings.data_dir / "cache" / "lab")


@pytest.fixture
def quick(ready: None, monkeypatch: pytest.MonkeyPatch) -> None:
    """Streams that are over at once: only the burst is sent."""
    ticks = iter([0.0, 0.0, 10.0, 10.0])
    monkeypatch.setattr(lab_live, "_steady", lambda: next(ticks, 10.0))
    monkeypatch.setattr(lab_live, "STEP_SECONDS", 0)


def _note() -> LiveRequest:
    return LiveRequest(at=0, file="live.mp3", answer="whole", range=None, status=200)


@pytest.mark.usefixtures("ready")
@pytest.mark.parametrize("name", TYPES)
def test_the_loop_repeats_without_a_step(settings: Settings, name: str) -> None:
    loop = lab_live._loop(settings.data_dir, name)
    assert len(loop) == LOOP_SECONDS * 48000 / SOUNDS[name][1]
    decoded = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", "pipe:0", "-ac", "1", "-f", "s16le", "pipe:1"],
        input=b"".join([*loop, *loop[:200]]),
        capture_output=True,
        check=True,
    )
    assert decoded.stderr == b""
    samples = np.frombuffer(decoded.stdout, dtype="<i2").astype(int)
    seconds = len(samples) / 48000
    assert seconds == pytest.approx(LOOP_SECONDS + 200 * SOUNDS[name][1] / 48000, abs=0.1)
    join = LOOP_SECONDS * 48000
    steps = np.abs(np.diff(samples))
    # No louder than anywhere else, and no silence.
    assert steps[join - 4800 : join + 4800].max() <= steps[48000:96000].max() * 2
    assert np.abs(samples[join - 2400 : join + 2400]).max() > 1000


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize("name", TYPES)
def test_the_whole_answer_ignores_a_range(client: TestClient, name: str) -> None:
    response = client.get(f"/api/lab/live/whole/{name}?cut=5", headers={"Range": "bytes=0-1"})
    assert response.status_code == 200
    assert response.headers["content-type"] == TYPES[name]
    assert response.headers["cache-control"] == "no-store"
    assert "content-length" not in response.headers
    assert "accept-ranges" not in response.headers
    assert len(response.content) > 10_000


@pytest.mark.usefixtures("ready")
@pytest.mark.parametrize("name", TYPES)
def test_the_partial_answer_gives_the_two_bytes(client: TestClient, name: str) -> None:
    response = client.get(f"/api/lab/live/partial/{name}", headers={"Range": "bytes=0-1"})
    assert response.status_code == 206
    assert response.headers["content-range"] == f"bytes 0-1/{MADE_UP_LENGTH}"
    assert response.headers["content-length"] == "2"
    assert response.content[0] == 0xFF


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize("wish", ["bytes=0-", f"bytes=0-{MADE_UP_LENGTH - 1}"])
def test_the_partial_answer_to_the_rest_is_live(client: TestClient, wish: str) -> None:
    response = client.get("/api/lab/live/partial/live.mp3?cut=5", headers={"Range": wish})
    assert response.status_code == 206
    assert response.headers["content-range"] == f"bytes 0-{MADE_UP_LENGTH - 1}/{MADE_UP_LENGTH}"
    assert "content-length" not in response.headers
    assert len(response.content) > 10_000


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize("wish", [None, "bytes=5-1", "bytes=-5", "lines=1-2", "bytes=0-1,4-5"])
def test_the_partial_answer_without_a_range_it_knows(client: TestClient, wish: str | None) -> None:
    headers = {"Range": wish} if wish else {}
    response = client.get("/api/lab/live/partial/live.mp3?cut=5", headers=headers)
    assert response.status_code == 200
    assert response.headers["accept-ranges"] == "bytes"
    assert "content-range" not in response.headers


@pytest.mark.parametrize(
    ("path", "status"),
    [("whole/other.mp3", 404), ("other/live.mp3", 400), ("whole/live.mp3?cut=0", 400),
     ("whole/live.mp3?cut=99999", 400), ("whole/live.mp3?reserve=61", 400)],
)  # fmt: skip
def test_what_it_refuses(client: TestClient, path: str, status: int) -> None:
    assert client.get(f"/api/lab/live/{path}").status_code == status


def test_it_is_sent_as_fast_as_it_plays_after_a_burst(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = {"now": 100.0}

    async def sleep(seconds: float) -> None:
        clock["now"] += seconds

    monkeypatch.setattr(lab_live, "_steady", lambda: clock["now"])
    monkeypatch.setattr(lab_live, "_sleep", sleep)
    # Ten frames in a second.
    sound = [bytes([at % 256]) for at in range(LOOP_SECONDS * 10)]
    note = _note()

    async def pieces() -> list[bytes]:
        return [piece async for piece in lab_live._live(sound, note, 20)]

    sent = asyncio.run(pieces())
    assert len(sent[0]) == BURST_SECONDS * 10
    assert len(b"".join(sent)) == pytest.approx((BURST_SECONDS + 20) * 10, abs=5)
    assert note.ended_by == "server"
    assert note.seconds == 20
    assert note.bytes == len(b"".join(sent))


def test_everyone_hears_the_same_moment(monkeypatch: pytest.MonkeyPatch) -> None:
    sound = [at.to_bytes(2, "big") for at in range(LOOP_SECONDS * 10)]

    async def first(at: float) -> bytes:
        monkeypatch.setattr(lab_live, "_clock", lambda: at)
        stream = lab_live._live(sound, _note(), 20)
        piece = await anext(stream)
        await stream.aclose()  # type: ignore[attr-defined]
        return piece

    one = asyncio.run(first(1000.0))
    later = asyncio.run(first(1001.0))
    assert later[: -10 * 2] == one[10 * 2 :]


@pytest.mark.usefixtures("quick")
@pytest.mark.parametrize(("query", "seconds"), [("", BURST_SECONDS), ("&reserve=30", 30)])
def test_a_reserve_comes_first(client: TestClient, query: str, seconds: int) -> None:
    client.get(f"/api/lab/live/whole/live.mp3?cut=5{query}")
    (stream,) = client.get("/api/lab/live/requests").json()
    assert stream["bytes"] == pytest.approx(seconds * 16_000, abs=400)


def _at(monkeypatch: pytest.MonkeyPatch, now: float) -> None:
    """A request at this moment gets what is there, and is over."""
    ticks = iter([0.0, 0.0, 10.0, 10.0])
    monkeypatch.setattr(lab_live, "_steady", lambda: next(ticks, 10.0))
    monkeypatch.setattr(lab_live, "STEP_SECONDS", 0)
    monkeypatch.setattr(lab_live, "_clock", lambda: now)


@pytest.mark.usefixtures("ready")
@pytest.mark.parametrize("name", TYPES)
def test_with_a_reserve_a_broken_stream_goes_on_at_the_same_byte(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, name: str
) -> None:
    url = f"/api/lab/live/whole/{name}?n=7&cut=5&reserve=30"
    _at(monkeypatch, 1000.0)
    whole = client.get(url, headers={"Range": "bytes=0-"})
    assert whole.status_code == 200
    kept = 100_001  # in the middle of a frame
    _at(monkeypatch, 1020.0)
    rest = client.get(url, headers={"Range": f"bytes={kept}-"})
    assert rest.status_code == 206
    assert rest.headers["content-range"] == f"bytes {kept}-{MADE_UP_LENGTH - 1}/*"
    assert rest.content.startswith(whole.content[kept:])
    # And everything since, so that the reserve is full again.
    per_second = len(whole.content) / 30
    assert len(rest.content) == pytest.approx(50 * per_second - kept, abs=per_second)


@pytest.mark.usefixtures("ready")
def test_a_stream_that_broke_long_ago_goes_on_with_a_whole_frame(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = "/api/lab/live/whole/live.mp3?n=7&cut=5&reserve=30"
    _at(monkeypatch, 1000.0)
    client.get(url)
    _at(monkeypatch, 9000.0)
    rest = client.get(url, headers={"Range": "bytes=100001-"})
    assert rest.status_code == 206
    assert rest.content[0] == 0xFF
    assert len(rest.content) == pytest.approx(30 * 16_000, abs=400)


@pytest.mark.usefixtures("ready")
@pytest.mark.parametrize("query", ["n=8&reserve=30", "n=7", "reserve=30"])
def test_nothing_to_go_on_with(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, query: str
) -> None:
    _at(monkeypatch, 1000.0)
    client.get("/api/lab/live/whole/live.mp3?n=7&cut=5&reserve=30")
    _at(monkeypatch, 1001.0)
    response = client.get(
        f"/api/lab/live/whole/live.mp3?cut=5&{query}", headers={"Range": "bytes=100001-"}
    )
    assert response.status_code == 200


def test_a_listener_who_falls_behind_is_dropped(monkeypatch: pytest.MonkeyPatch) -> None:
    ticks = iter([0.0, 0.0, 60.0, 60.0])
    monkeypatch.setattr(lab_live, "_steady", lambda: next(ticks))
    monkeypatch.setattr(lab_live, "STEP_SECONDS", 0)
    note = _note()

    async def pieces() -> int:
        return len([piece async for piece in lab_live._live([b"x"] * 480, note, 900)])

    assert asyncio.run(pieces()) == 1
    assert note.ended_by == "too slow"


def test_a_device_that_leaves(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(lab_live, "STEP_SECONDS", 0)
    note = _note()

    async def leave() -> None:
        stream = lab_live._live([b"x"] * 480, note, 900)
        await anext(stream)
        await stream.aclose()  # type: ignore[attr-defined]

    asyncio.run(leave())
    assert note.ended_by == "device"


@pytest.mark.usefixtures("quick")
def test_the_list_of_what_was_asked_for(client: TestClient) -> None:
    client.get("/api/lab/live/partial/live.mp3", headers={"Range": "bytes=0-1"})
    client.get("/api/lab/live/whole/live.aac?cut=5")
    probe, stream = client.get("/api/lab/live/requests").json()
    assert (probe["range"], probe["status"], probe["bytes"]) == ("bytes=0-1", 206, 2)
    assert (stream["file"], stream["answer"], stream["range"]) == ("live.aac", "whole", None)
    assert stream["status"] == 200
    assert stream["endedBy"] == "server"
    assert stream["bytes"] > 10_000


def test_the_name_changes(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    names = []
    start = time.time()
    for later in islice(range(0, 100, 10), 3):
        monkeypatch.setattr(lab_live, "_clock", lambda later=later: start + later)
        names.append(client.get("/api/lab/live/now").json()["name"])
    assert len(set(names)) == 3


def test_without_ffmpeg(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    monkeypatch.setenv("PATH", str(tmp_path_factory.mktemp("empty")))
    response = client.get("/api/lab/live/whole/live.mp3")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "lab_unavailable"
