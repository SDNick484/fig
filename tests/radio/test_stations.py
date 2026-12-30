"""The station routes, with made-up stations on the loopback."""

import asyncio
import contextlib
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.radio import stations
from tests.radio.station import MP3, OGG, Handler, Net, answer

PLS = "audio/x-scpls"
SECRET = "radio.example.com/hidden-path"
URL = "http://radio.example.com/live"
SOUND = answer(MP3 * 10)
DAY = 24 * 60 * 60


class Fig:
    """The application and its network of made-up stations, in one event loop."""

    def __init__(self, app: FastAPI, net: Net, client: httpx.AsyncClient) -> None:
        self.app = app
        self.net = net
        self.client = client
        self.db: Database = app.state.db

    async def add(self, path: str = "/live", **body: object) -> httpx.Response:
        body.setdefault("address", f"http://radio.example.com{path}")
        return await self.client.post("/api/radio/stations", json=body)

    async def added(self, name: str) -> int:
        reply = await self.add(f"/{name.replace(' ', '-')}", name=name)
        assert reply.status_code == 201, reply.text
        station_id: int = reply.json()["id"]
        return station_id

    async def names(self) -> list[str]:
        reply = await self.client.get("/api/radio/stations")
        assert reply.status_code == 200, reply.text
        return [entry["name"] for entry in reply.json()["stations"]]

    def positions(self) -> list[int]:
        with self.db.read() as conn:
            rows = conn.execute(
                "SELECT position FROM radio_stations WHERE removed_at IS NULL ORDER BY position"
            )
            return [row[0] for row in rows]

    def fill(self, count: int) -> None:
        with self.db.write() as conn:
            for n in range(count):
                stations.add(conn, f"Station {n}", f"http://radio.example.com/{n}", "mp3", None)


@pytest.fixture
def online(settings: Settings) -> Settings:
    return replace(settings, providers_enabled=True)


@asynccontextmanager
async def running(settings: Settings, reply: bytes | Handler = SOUND) -> AsyncIterator[Fig]:
    app = create_app(settings)
    async with Net() as net:
        await net.station("radio.example.com", reply)
        app.state.radio_fetcher = net.fetcher
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://testserver",
            headers={"X-Requested-With": "XMLHttpRequest"},
        ) as client:
            yield Fig(app, net, client)


def run(
    settings: Settings,
    test: Callable[[Fig], Coroutine[Any, Any, None]],
    reply: bytes | Handler = SOUND,
) -> None:
    async def main() -> None:
        async with asyncio.timeout(20), running(settings, reply) as fig:
            await test(fig)

    asyncio.run(main())


def code(reply: httpx.Response) -> tuple[int, str]:
    return reply.status_code, reply.json()["error"]["code"]


class Held:
    """A station that answers only when it is let go."""

    def __init__(self) -> None:
        self.go = asyncio.Event()
        self.waiting = 0

    async def __call__(self, writer: asyncio.StreamWriter) -> None:
        self.waiting += 1
        await self.go.wait()
        writer.write(SOUND)
        await writer.drain()

    async def until(self, count: int) -> None:
        while self.waiting < count:
            await asyncio.sleep(0.005)


# Adding


def test_add_tries_the_address_and_lists_it(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.add(name="  Example Jazz  ")
        assert reply.status_code == 201, reply.text
        station = reply.json()
        assert station == {
            "id": station["id"],
            "name": "Example Jazz",
            "kind": "mp3",
            "bitrate": 96,
        }
        assert (await fig.client.get("/api/radio/stations")).json() == {"stations": [station]}
        assert len(fig.net.requests) == 1
        await fig.net.closed.wait()  # not left open
        with fig.db.read() as conn:
            found = stations.find(conn, station["id"])
        assert found is not None
        assert found.address == URL

    run(online, test, answer(MP3 * 10, "audio/mpeg", "icy-br: 96"))


def test_a_failed_try_stores_nothing(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        for address, expected in (
            (URL, (400, "not_a_stream")),
            ("http://127.0.0.1/", (400, "not_allowed")),
            ("http://gone.example.com:81/", (502, "no_answer")),
        ):
            fig.net.addresses["gone.example.com"] = ["1.0.0.1"]
            reply = await fig.add(address=address)
            assert code(reply) == expected
        assert await fig.names() == []

    run(online, test, answer(b"<html>", "text/html"))


def playlist(text: str, kind: str) -> bytes:
    """A playlist file that ends where its length says."""
    return answer(text.encode(), kind, f"Content-Length: {len(text)}")


def test_hls_has_its_own_error(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        assert code(await fig.add()) == (400, "hls")

    run(online, test, playlist("#EXTM3U\n#EXT-X-VERSION:3\n", "audio/x-mpegurl"))


@pytest.mark.parametrize(
    ("given", "headers", "expected"),
    [
        (None, ["icy-name:  Sample Classical \x07"], "Sample Classical"),
        ("Mine", ["icy-name: Sample Classical"], "Mine"),
        ("  ", ["icy-name: Sample Classical"], "Sample Classical"),
        (None, [], "radio.example.com"),
        (None, ["icy-name:   "], "radio.example.com"),
        ("Ex\x00am\nple\u2028 Jazz\ud800", [], "Example Jazz"),
        ("x" * 255, [], "x" * 255),
    ],
)
def test_the_name(online: Settings, given: str | None, headers: list[str], expected: str) -> None:
    async def test(fig: Fig) -> None:
        body = {"address": URL} | ({} if given is None else {"name": given})
        # Sent by hand, as httpx cannot encode half of a surrogate pair.
        reply = await fig.client.post("/api/radio/stations", content=json.dumps(body))
        assert reply.status_code == 201, reply.text
        assert reply.json()["name"] == expected

    run(online, test, answer(MP3 * 10, "audio/mpeg", *headers))


def test_ogg_is_another_kind(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.add()
        assert (reply.json()["kind"], reply.json()["bitrate"]) == ("other", None)

    run(online, test, answer(OGG, "application/ogg"))


@pytest.mark.parametrize(
    "body",
    [
        f'"http://{SECRET}"',
        f'{{"address": "http://{SECRET}"',
        f'{{"address": ["http://{SECRET}"]}}',
        f'{{"addres": "http://{SECRET}"}}',
        f'{{"address": "http://{SECRET}", "name": 5}}',
        f'{{"address": "http://{SECRET}", "name": "{"x" * 256}"}}',
        f'{{"address": "http://{SECRET}", "directoryId": "abc"}}',
        '{"directoryId": "abc"}',
        "[" * 100_000,
    ],
)
def test_a_bad_request_is_not_tried_or_quoted(online: Settings, body: str) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.client.post("/api/radio/stations", content=body)
        assert code(reply) == (400, "bad_request")
        assert "hidden-path" not in reply.text
        assert fig.net.asked == []

    run(online, test)


def test_the_body_has_a_limit(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.client.post("/api/radio/stations", content=b" " * (2**20 + 1))
        assert code(reply) == (413, "too_large")

    run(online, test)


def test_no_log_line_or_error_holds_the_address(
    online: Settings, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)

    async def test(fig: Fig) -> None:
        for address in (f"http://{SECRET}", f"ftp://{SECRET}", f"http://user@{SECRET}"):
            reply = await fig.add(address=address)
            assert "hidden-path" not in reply.text

    run(online, test)
    # httpx logs what the test's own client asks of fig, which holds no station.
    assert "hidden-path" not in caplog.text


def test_the_same_address_twice(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        assert (await fig.add()).status_code == 201
        for address in (URL, "HTTP://Radio.Example.Com:80/live#top"):
            assert code(await fig.add(address=address)) == (409, "station_exists")
        assert len(await fig.names()) == 1

    run(online, test)


def test_the_same_station_through_a_playlist_file(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        await fig.net.station(
            "list.example.com",
            playlist(f"[playlist]\nFile1={URL}\n", PLS),
            address="1.0.0.1",
        )
        assert (await fig.add()).status_code == 201
        reply = await fig.add(address="http://list.example.com/a.pls")
        assert code(reply) == (409, "station_exists")

    run(online, test)


def test_the_201st(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        fig.fill(199)
        assert (await fig.add()).status_code == 201
        assert code(await fig.add("/more")) == (409, "too_many_stations")
        # A full list still says that it has this one.
        assert code(await fig.add()) == (409, "station_exists")
        assert fig.positions() == list(range(200))

    run(online, test)


def test_two_people_add_the_same_address_at_once(online: Settings) -> None:
    held = Held()

    async def test(fig: Fig) -> None:
        adds = [asyncio.create_task(fig.add()) for _ in range(2)]
        await held.until(2)
        held.go.set()
        replies = await asyncio.gather(*adds)
        assert sorted(reply.status_code for reply in replies) == [201, 409]
        assert len(await fig.names()) == 1

    run(online, test, held)


def test_two_tries_at_a_time(online: Settings) -> None:
    held = Held()

    async def test(fig: Fig) -> None:
        adds = [asyncio.create_task(fig.add(f"/{n}")) for n in range(2)]
        await held.until(2)
        assert code(await fig.add("/third")) == (429, "busy")
        assert len(fig.net.requests) == 2
        held.go.set()
        assert [reply.status_code for reply in await asyncio.gather(*adds)] == [201, 201]
        assert (await fig.add("/third")).status_code == 201

    run(online, test, held)


def test_a_try_that_is_given_up_frees_its_place(online: Settings) -> None:
    """As a try that the server cancels. One whose client only goes away ends by itself."""
    held = Held()

    async def test(fig: Fig) -> None:
        adds = [asyncio.create_task(fig.add(f"/{n}")) for n in range(2)]
        await held.until(2)
        for task in adds:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
        held.go.set()
        assert (await fig.add("/after")).status_code == 201
        assert await fig.names() == ["radio.example.com"]

    run(online, test, held)


# The list


def test_change_the_name_and_the_place(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        a, b, c = [await fig.added(name) for name in ("A", "B", "C")]
        reply = await fig.client.patch(f"/api/radio/stations/{c}", json={"position": 0})
        assert reply.json() == {"id": c, "name": "C", "kind": "mp3", "bitrate": None}
        assert await fig.names() == ["C", "A", "B"]
        await fig.client.patch(f"/api/radio/stations/{c}", json={"position": 10**30})
        assert await fig.names() == ["A", "B", "C"]
        reply = await fig.client.patch(
            f"/api/radio/stations/{a}", json={"name": " Test\u0007 FM ", "position": 1}
        )
        assert reply.json()["name"] == "Test FM"
        assert await fig.names() == ["B", "Test FM", "C"]
        assert fig.positions() == [0, 1, 2]
        assert (await fig.client.patch(f"/api/radio/stations/{b}", json={})).status_code == 200
        for change in ({"name": "  "}, {"name": "x" * 256}, {"position": -1}, {"position": "1"}):
            reply = await fig.client.patch(f"/api/radio/stations/{b}", json=change)
            assert code(reply) == (400, "bad_request")
        assert await fig.names() == ["B", "Test FM", "C"]

    run(online, test)


@pytest.mark.parametrize("station_id", ["7", "0", "-1", str(10**30)])
def test_no_such_station(online: Settings, station_id: str) -> None:
    async def test(fig: Fig) -> None:
        path = f"/api/radio/stations/{station_id}"
        for reply in (
            await fig.client.patch(path, json={"name": "A"}),
            await fig.client.delete(path),
            await fig.client.post(f"{path}/restore"),
        ):
            assert code(reply) == (404, "not_found")
        with fig.db.read() as conn:
            assert stations.find(conn, int(station_id)) is None

    run(online, test)


def test_remove_and_restore(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        _, b, _ = [await fig.added(name) for name in ("A", "B", "C")]
        reply = await fig.client.delete(f"/api/radio/stations/{b}")
        assert (reply.status_code, reply.content) == (204, b"")
        assert await fig.names() == ["A", "C"]
        assert fig.positions() == [0, 1]
        with fig.db.read() as conn:
            assert stations.find(conn, b) is None
        assert code(await fig.client.delete(f"/api/radio/stations/{b}")) == (404, "not_found")
        renamed = await fig.client.patch(f"/api/radio/stations/{b}", json={"name": "D"})
        assert code(renamed) == (404, "not_found")

        tried = len(fig.net.requests)
        reply = await fig.client.post(f"/api/radio/stations/{b}/restore")
        assert reply.status_code == 200
        assert reply.json() == {"id": b, "name": "B", "kind": "mp3", "bitrate": None}
        assert len(fig.net.requests) == tried
        assert await fig.names() == ["A", "B", "C"]
        assert fig.positions() == [0, 1, 2]
        # A second Undo changes nothing.
        assert (await fig.client.post(f"/api/radio/stations/{b}/restore")).status_code == 200
        assert await fig.names() == ["A", "B", "C"]

    run(online, test)


def test_restore_past_the_end(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        a, b, c = [await fig.added(name) for name in ("A", "B", "C")]
        for station_id in (c, b, a):
            await fig.client.delete(f"/api/radio/stations/{station_id}")
        await fig.client.post(f"/api/radio/stations/{c}/restore")
        await fig.client.post(f"/api/radio/stations/{a}/restore")
        assert await fig.names() == ["A", "C"]
        assert fig.positions() == [0, 1]

    run(online, test)


def test_restore_into_a_full_list(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        a = await fig.added("A")
        await fig.client.delete(f"/api/radio/stations/{a}")
        fig.fill(200)
        reply = await fig.client.post(f"/api/radio/stations/{a}/restore")
        assert code(reply) == (409, "too_many_stations")
        assert fig.positions() == list(range(200))

    run(online, test)


def test_restore_after_the_address_was_added_again(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        a = await fig.added("A")
        await fig.client.delete(f"/api/radio/stations/{a}")
        again = await fig.added("A")
        assert again != a
        reply = await fig.client.post(f"/api/radio/stations/{a}/restore")
        assert code(reply) == (409, "station_exists")
        assert await fig.names() == ["A"]

    run(online, test)


def test_old_removals_are_deleted_at_the_next_one(
    online: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 1_000_000.0
    monkeypatch.setattr(stations.time, "time", lambda: now)

    async def test(fig: Fig) -> None:
        nonlocal now
        a, b, c, d = [await fig.added(name) for name in ("A", "B", "C", "D")]
        await fig.client.delete(f"/api/radio/stations/{a}")
        now += 60
        await fig.client.delete(f"/api/radio/stations/{b}")
        now += DAY - 30  # A is now more than a day gone, and B is not
        await fig.client.delete(f"/api/radio/stations/{c}")
        reply = await fig.client.post(f"/api/radio/stations/{a}/restore")
        assert code(reply) == (404, "not_found")
        assert (await fig.client.post(f"/api/radio/stations/{b}/restore")).status_code == 200
        with fig.db.read() as conn:
            kept = [row[0] for row in conn.execute("SELECT id FROM radio_stations ORDER BY id")]
        assert kept == [b, c, d]

    run(online, test)


def test_no_answer_holds_an_address(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        path = "/api/radio/stations"
        added = await fig.add("/hidden-path")
        station = f"{path}/{added.json()['id']}"
        replies = [
            added,
            await fig.client.get(path),
            await fig.client.patch(station, json={"position": 0}),
            await fig.client.delete(station),
            await fig.client.post(f"{station}/restore"),
            await fig.add("/hidden-path"),
        ]
        for reply in replies:
            assert "hidden-path" not in reply.text
            assert "http:" not in reply.text

    run(online, test)


def test_every_route_is_off_without_providers(settings: Settings) -> None:
    async def test(fig: Fig) -> None:
        path = "/api/radio/stations"
        # Every page asks this at its start, so it is no error, which a browser would report.
        reply = await fig.client.get(path)
        assert (reply.status_code, reply.json()) == (200, {"stations": None})
        for reply in (
            await fig.add(),
            await fig.client.post(path, content=b"not JSON"),
            await fig.client.patch(f"{path}/1", json={"name": "A"}),
            await fig.client.delete(f"{path}/1"),
            await fig.client.post(f"{path}/1/restore"),
        ):
            assert code(reply) == (403, "radio_off")
        assert fig.net.asked == []

    run(settings, test)
