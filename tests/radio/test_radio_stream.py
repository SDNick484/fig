"""The stream and `now`, with a real server, real connections, and made-up stations."""

import asyncio
import logging
import signal
import socket
import subprocess
import time
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
import uvicorn
from fastapi import FastAPI

from fig.api.radio_stream import LAST_BYTE
from fig.app import create_app
from fig.config import Settings
from fig.radio import hub as hub_module
from fig.radio import stations
from fig.radio.frames import Framer
from fig.radio.hub import Hub
from tests.processes import Start
from tests.radio.made_up import adts, mp3
from tests.radio.station import MP3, Handler, Net, answer, with_names

SOUND = mp3(2001)  # 48 seconds
WHOLE = mp3(2000)


class Fig:
    def __init__(self, app: FastAPI, net: Net, client: httpx.AsyncClient, port: int) -> None:
        self.app = app
        self.net = net
        self.client = client
        self.port = port
        self.hub: Hub = app.state.radio_hub

    def add(self, path: str = "live") -> int:
        with self.app.state.db.write() as conn:
            address = f"http://radio.example.com/{path}"
            return stations.add(conn, "Example Jazz", address, "mp3", 128).id

    async def get(self, path: str, **more: Any) -> httpx.Response:
        return await self.client.get(f"/api/radio/stations/{path}", **more)

    def stream(self, path: str, wanted: str | None = None) -> Any:
        headers = {"Range": wanted} if wanted else {}
        return self.client.stream("GET", f"/api/radio/stations/{path}", headers=headers)

    def listeners(self) -> int:
        return sum(len(station.listeners) for station in self.hub._stations.values())

    async def until(self, true: Callable[[], bool]) -> None:
        while not true():
            await asyncio.sleep(0.01)


async def read(reply: httpx.Response, size: int) -> bytes:
    """At least this much, and nothing after it is lost to the test."""
    got = b""
    async for data in reply.aiter_raw():
        got += data
        if len(got) >= size:
            break
    return got


@asynccontextmanager
async def running(settings: Settings, reply: bytes | Handler) -> AsyncIterator[Fig]:
    app = create_app(settings)
    sock = socket.create_server(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    config = uvicorn.Config(app, log_config=None, timeout_graceful_shutdown=0)
    server = uvicorn.Server(config)
    async with Net() as net:
        await net.station("radio.example.com", reply)
        app.state.radio_fetcher = net.fetcher
        serving = asyncio.create_task(server.serve(sockets=[sock]))
        try:
            async with httpx.AsyncClient(
                base_url=f"http://127.0.0.1:{port}",
                headers={"X-Requested-With": "XMLHttpRequest", "Host": "testserver"},
                limits=httpx.Limits(max_keepalive_connections=0),
            ) as client:
                yield Fig(app, net, client, port)
        finally:
            server.should_exit = True
            await serving


@pytest.fixture
def online(settings: Settings) -> Settings:
    return replace(settings, providers_enabled=True)


def run(
    settings: Settings,
    test: Callable[[Fig], Coroutine[Any, Any, None]],
    reply: bytes | Handler | None = None,
) -> None:
    async def main() -> None:
        async with asyncio.timeout(30), running(settings, reply or answer(SOUND)) as fig:
            await test(fig)

    asyncio.run(main())


def code(reply: httpx.Response) -> tuple[int, str]:
    return reply.status_code, reply.json()["error"]["code"]


# The contract of the stream


@pytest.mark.parametrize("wanted", [None, "bytes=0-", "bytes=0-1", "bytes=-500", "pages=1-2"])
def test_the_first_answer(online: Settings, wanted: str | None) -> None:
    async def test(fig: Fig) -> None:
        station = fig.add()
        async with fig.stream(f"{station}/stream?n=1", wanted) as reply:
            assert reply.status_code == 200
            assert reply.headers["content-type"] == "audio/mpeg"
            assert reply.headers["cache-control"] == "no-store"
            assert reply.headers["x-content-type-options"] == "nosniff"
            assert "content-length" not in reply.headers
            assert "content-range" not in reply.headers
            assert await read(reply, len(WHOLE)) == WHOLE

    run(online, test)


def test_aac_has_its_own_type(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        async with fig.stream(f"{fig.add()}/stream?n=1") as reply:
            assert reply.headers["content-type"] == "audio/aac"
            assert await read(reply, 2700) == adts(300) * 9

    run(online, test, answer(adts(300) * 10, "audio/aacp"))


def test_the_rest_of_a_stream(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        station = fig.add()
        async with fig.stream(f"{station}/stream?n=1") as reply:
            got = await read(reply, 50_001)
        for byte in (len(got), 50_001, 1):
            async with fig.stream(f"{station}/stream?n=1", f"bytes={byte}-") as reply:
                assert reply.status_code == 206
                assert reply.headers["content-range"] == f"bytes {byte}-{LAST_BYTE}/*"
                assert reply.headers["content-type"] == "audio/mpeg"
                assert "content-length" not in reply.headers
                assert await read(reply, len(WHOLE) - byte) == WHOLE[byte:]
        part = await fig.get(f"{station}/stream?n=1", headers={"Range": "bytes=1000-1999"})
        assert part.status_code == 206
        assert part.headers["content-range"] == "bytes 1000-1999/*"
        assert part.content == WHOLE[1000:2000]

    run(online, test)


def test_the_rest_of_an_unknown_stream_is_the_live_program(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        async with fig.stream(f"{fig.add()}/stream?n=7", "bytes=1234567-") as reply:
            assert reply.status_code == 206
            assert reply.headers["content-range"] == f"bytes 1234567-{LAST_BYTE}/*"
            assert await read(reply, len(WHOLE)) == WHOLE

    run(online, test)


def test_a_new_stream_goes_on_where_the_last_one_was_heard(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        station = fig.add()
        async with fig.stream(f"{station}/stream?n=1") as reply:
            await read(reply, 1)
        async with fig.stream(f"{station}/stream?n=2&from=1&at=24010") as reply:
            assert reply.status_code == 200
            assert await read(reply, len(WHOLE) // 2) == WHOLE[1000 * 384 :]

    run(online, test)


def test_who_falls_behind_gets_a_clean_end(
    online: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(hub_module, "AHEAD_SECONDS", 1e9)

    async def fast(writer: asyncio.StreamWriter) -> None:
        writer.write(answer())
        while True:
            writer.write(mp3(500))
            await writer.drain()
            await asyncio.sleep(0.002)

    async def test(fig: Fig) -> None:
        async with fig.stream(f"{fig.add()}/stream?n=1") as reply:
            assert reply.status_code == 200
            await fig.until(lambda: fig.listeners() == 0)  # it is still connected
            async for _ in reply.aiter_raw():  # raises if it breaks off
                pass

    run(online, test, fast)


# Who does not get one


def test_requests_that_make_no_sense(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        station = fig.add()
        for query in ("", "?n=-1", f"?n={2**48}", "?n=x", "?n=1&from=-1&at=0", "?n=1&from=1&at=-1"):
            assert code(await fig.get(f"{station}/stream{query}")) == (400, "bad_request")
        for path in ("99/stream?n=1", f"{2**70}/stream?n=1", "99/now"):
            assert code(await fig.get(path)) == (404, "not_found")
        assert fig.net.connected == []

    run(online, test)


def test_radio_is_off_without_providers(settings: Settings) -> None:
    async def test(fig: Fig) -> None:
        station = fig.add()
        assert code(await fig.get(f"{station}/stream?n=1")) == (403, "radio_off")
        assert code(await fig.get(f"{station}/now")) == (403, "radio_off")

    run(settings, test)


@pytest.mark.parametrize(
    ("reply", "problem"),
    [
        (answer(status="HTTP/1.1 404 Not Found"), "no_answer"),
        (answer(b"<html>" * 100, "text/html"), "not_a_stream"),
        (answer(MP3 * 2 + bytes(80_000)), "not_a_stream"),
    ],
)
def test_a_station_that_does_not_play(online: Settings, reply: bytes, problem: str) -> None:
    async def test(fig: Fig) -> None:
        station = fig.add()
        if reply.endswith(bytes(80_000)):
            # It begins like one. What it is comes out in the middle.
            async with fig.stream(f"{station}/stream?n=1") as stream:
                async for _ in stream.aiter_raw():
                    pass
        else:
            refused = await fig.get(f"{station}/stream?n=1")
            assert code(refused) == (502, problem)
            assert "example" not in refused.text.lower()
        now = await fig.get(f"{station}/now?n=1&at=0")
        assert now.json() == {"title": None, "problem": problem}
        assert now.headers["cache-control"] == "no-store"

    run(online, test, reply)


def test_a_fifth_station(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        async def listen(station: int) -> None:
            async with fig.stream(f"{station}/stream?n={station}") as reply:
                async for _ in reply.aiter_raw():
                    pass

        four = [asyncio.create_task(listen(fig.add(str(n)))) for n in range(4)]
        await fig.until(lambda: fig.listeners() == 4)
        fifth = fig.add("5")
        assert code(await fig.get(f"{fifth}/stream?n=5")) == (503, "too_many")
        assert (await fig.get(f"{fifth}/now?n=5&at=0")).json()["problem"] == "too_many"
        assert not any(task.done() for task in four)
        for task in four:
            task.cancel()
        await fig.until(lambda: fig.listeners() == 0)
        async with fig.stream(f"{fifth}/stream?n=6") as reply:
            assert reply.status_code == 200

    run(online, test)


# Coming and going


def test_who_hangs_up_is_noticed_also_before_the_station_answers(online: Settings) -> None:
    async def silent(writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(3600)

    async def test(fig: Fig) -> None:
        station = fig.add()
        joining = asyncio.create_task(fig.get(f"{station}/stream?n=1"))
        await fig.until(lambda: fig.listeners() == 1)
        joining.cancel()
        with suppress(asyncio.CancelledError):
            await joining
        await fig.until(lambda: fig.listeners() == 0)

    run(online, test, silent)


def test_a_station_that_is_renamed_or_removed_plays_on(online: Settings) -> None:
    go = asyncio.Event()

    async def station_sends(writer: asyncio.StreamWriter) -> None:
        names = (b"StreamTitle='A song';",)
        writer.write(answer(b"", "audio/mpeg", "icy-metaint: 3840"))
        writer.write(with_names(mp3(500), 3840, *names))
        await go.wait()
        writer.write(with_names(mp3(500, 500), 3840))
        await writer.drain()

    async def test(fig: Fig) -> None:
        station = fig.add()
        async with fig.stream(f"{station}/stream?n=1") as reply:
            sound = reply.aiter_raw()
            got = b""
            while len(got) < 499 * 384:
                got += await anext(sound)
            await fig.client.patch(f"/api/radio/stations/{station}", json={"name": "Test FM"})
            await fig.client.delete(f"/api/radio/stations/{station}")
            go.set()
            while len(got) < 999 * 384:
                got += await anext(sound)
            assert got == mp3(999)
            now = await fig.get(f"{station}/now?n=1&at=5000")
            assert now.json() == {"title": "A song", "problem": None}
            assert code(await fig.get(f"{station}/stream?n=2")) == (404, "not_found")

    run(online, test, station_sends)


def test_ogg_is_converted(online: Settings) -> None:
    source = ["-f", "lavfi", "-i", "sine=duration=8", "-c:a", "libvorbis", "-f", "ogg", "-"]
    ogg = subprocess.run(["ffmpeg", "-v", "error", *source], capture_output=True, check=True).stdout

    async def test(fig: Fig) -> None:
        async with fig.stream(f"{fig.add()}/stream?n=1") as reply:
            assert reply.headers["content-type"] == "audio/aac"
            framer, seconds = Framer("aac"), 0.0
            async for data in reply.aiter_raw():
                seconds += sum(frame.seconds for frame in framer.take(data))
                if seconds > 5:
                    break
        started = time.monotonic()
        await fig.hub.stop()
        assert time.monotonic() - started < 2
        children = Path("/proc/self/task").glob("*/children")
        assert not any(file.read_text().split() for file in children)

    run(online, test, answer(ogg, "application/ogg"))


def test_nothing_is_logged(online: Settings, caplog: pytest.LogCaptureFixture) -> None:
    async def test(fig: Fig) -> None:
        station = fig.add("secret-path")
        async with fig.stream(f"{station}/stream?n=1") as reply:
            await read(reply, 1)
        await fig.get(f"{station}/now")
        await fig.client.get("/api/health")

    names = answer(
        with_names(SOUND, 1000, b"StreamTitle='A song';"), "audio/mpeg", "icy-metaint: 1000"
    )
    with caplog.at_level(logging.DEBUG):
        run(online, test, names)
    # The test's own client says what it asks for.
    lines = [r.getMessage() for r in caplog.records if not r.name.startswith(("httpx", "httpcore"))]
    assert any("/api/health" in line for line in lines)  # the server's log of requests is on
    said = "\n".join(lines).lower()
    for word in ("radio.example.com", "secret-path", "a song", "example jazz", "/stream", "/now"):
        assert word not in said


# A whole server in another process

SERVER = """
import asyncio, dataclasses, re, sys
from pathlib import Path
import uvicorn
from fig.app import create_app
from fig.config import Settings
from fig.radio import stations
from tests.radio.made_up import adts
from tests.radio.station import Net, answer

def memory():
    return int(re.search(r"VmRSS:\\s+(\\d+)", Path("/proc/self/status").read_text())[1])

async def endless(writer):
    writer.write(answer(b"", "audio/aac"))
    sound = adts(2048) * 8
    while True:  # 768 kbps, so that the minute it may be ahead is nearly all of the 6 MB
        writer.write(sound)
        await writer.drain()

async def main():
    folder = Path(sys.argv[1])
    (folder / "music").mkdir()
    settings = Settings(music_dir=folder / "music", data_dir=folder / "data",
        allowed_hosts=["testserver"], web_dir=None, run_worker=False)
    app = create_app(settings)
    with app.state.db.write() as conn:
        for n in range(1, 5):
            stations.add(conn, "Example Jazz", f"http://radio.example.com/{n}", "aac", None)
    async with Net() as net:
        await net.station("radio.example.com", endless)
        app.state.radio_fetcher = net.fetcher
        config = uvicorn.Config(app, port=0, log_level="critical", timeout_graceful_shutdown=3)
        server = uvicorn.Server(config)
        async def talk():
            while not server.started:
                await asyncio.sleep(0.01)
            print(server.servers[0].sockets[0].getsockname()[1], flush=True)
            while await asyncio.to_thread(sys.stdin.readline):
                kept = [s.kept.end - s.kept.start for s in app.state.radio_hub._stations.values()]
                print(memory(), sum(kept), sum(len(s.listeners)
                    for s in app.state.radio_hub._stations.values()), flush=True)
        talking = asyncio.create_task(talk())
        await server.serve()  # and then ends with the signal that stopped it

asyncio.run(main())
"""


def ask(port: int, station: int, n: int) -> socket.socket:
    sock = socket.create_connection(("127.0.0.1", port))
    path = f"/api/radio/stations/{station}/stream?n={n}"
    sock.sendall(f"GET {path} HTTP/1.1\r\nHost: testserver\r\n\r\n".encode())
    return sock


def test_memory_and_a_stop_with_everyone_listening(start: Start, tmp_path: Path) -> None:
    server = start(SERVER, tmp_path)
    port = int(server.hear())
    with ask(port, 1, 0) as first:  # so that everything is loaded
        assert first.recv(100).startswith(b"HTTP/1.1 200")
    server.tell()
    memory, kept, _ = map(int, server.hear().split())
    before = memory - kept // 1024  # with nothing playing

    # They take what comes first, and then nothing, which is the most that a server has to hold.
    socks = [ask(port, station, station * 10 + n) for n in range(5) for station in range(1, 5)]
    try:
        for sock in socks:
            assert sock.recv(100).startswith(b"HTTP/1.1 200")
        while True:
            server.tell()
            after, kept, listeners = map(int, server.hear().split())
            if kept > 21.5 * 2**20:
                break
            time.sleep(0.05)
        assert listeners == 20
        assert after - before < 60 * 1024

        started = time.monotonic()
        server.process.terminate()
        assert server.process.wait(10) == -signal.SIGTERM
        assert time.monotonic() - started < 5
    finally:
        for sock in socks:
            sock.close()
