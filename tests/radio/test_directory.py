"""The station directory: its requests are answered here, and the stations are made up."""

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any

import httpx
import pytest

from fig.app import create_app
from fig.config import Settings
from fig.providers.http import Limits
from fig.providers.service import ProviderService, Shared
from fig.radio.directory import Directory
from tests.radio.station import MP3, Net, answer

A = "de1.api.radio-browser.info"
B = "fi1.api.radio-browser.info"
JAZZ_ID = "11111111-1111-4111-8111-111111111111"
CLASSICAL_ID = "22222222-2222-4222-8222-222222222222"
ADDRESS = "http://radio.example.com/jazz"
WORDS = "quokka tunes"


def entry(number: int = 1, **changes: Any) -> dict[str, Any]:
    """A station as the directory sends it, cut down to what fig reads."""
    made: dict[str, Any] = {
        "stationuuid": f"{number:08d}-1111-4111-8111-111111111111",
        "name": f"Example Station {number}",
        "url": f"http://radio.example.com/{number}",
        "url_resolved": f"http://radio.example.com/{number}-now",
        "codec": "MP3",
        "bitrate": 128,
        "hls": 0,
        "lastcheckok": 1,
        "countrycode": "CH",
        "country": "Switzerland",
    }
    return made | changes


JAZZ = entry(stationuuid=JAZZ_ID, name="Example Jazz", url=ADDRESS)


class Radios:
    """A made-up directory. `down` names the hosts that do not answer."""

    def __init__(self, *entries: dict[str, Any]) -> None:
        self.entries = list(entries)
        self.servers: list[Any] = [{"name": A, "ip": "192.0.2.1"}, {"name": B, "ip": "192.0.2.2"}]
        self.down: set[str] = set()
        self.status = 200
        self.body: bytes | None = None  # in place of the stations
        self.asked: list[httpx.URL] = []
        self.hosts: list[str] = []
        self.now = 1000.0
        self.slept: list[float] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        host = request.headers["host"]
        url = request.url.copy_with(host=host)
        self.asked.append(url)
        self.hosts.append(host)
        if host in self.down:
            raise httpx.ConnectError(f"cannot connect to {url}", request=request)
        if url.path == "/json/servers":
            return httpx.Response(200, json=self.servers)
        if self.body is not None or self.status != 200:
            return httpx.Response(self.status, content=self.body or b"")
        entries = self.entries
        if url.path == "/json/stations/byuuid":
            entries = [e for e in entries if e["stationuuid"] == url.params["uuids"]]
        return httpx.Response(200, json=entries)

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds

    def providers(self, settings: Settings, db: Any) -> ProviderService:
        limits = Limits(clock=lambda: self.now, sleep=self.sleep)
        return ProviderService(
            db,
            settings,
            providers=(),
            transport=httpx.MockTransport(self.handle),
            resolve=lambda *a, **k: [(0, 0, 0, "", ("1.1.1.1", 443))],
            shared=Shared(limits),
        )

    def searches(self) -> list[httpx.URL]:
        return [url for url in self.asked if url.path != "/json/servers"]


@pytest.fixture
def online(settings: Settings) -> Settings:
    return replace(settings, providers_enabled=True)


class Fig:
    def __init__(self, app: Any, net: Net, client: httpx.AsyncClient, radios: Radios) -> None:
        self.app = app
        self.net = net
        self.client = client
        self.radios = radios

    async def search(self, q: str = WORDS) -> httpx.Response:
        return await self.client.get("/api/radio/search", params={"q": q})

    async def results(self, q: str = WORDS) -> list[dict[str, Any]]:
        reply = await self.search(q)
        assert reply.status_code == 200, reply.text
        results: list[dict[str, Any]] = reply.json()["results"]
        return results

    async def add(self, directory_id: object = JAZZ_ID, **body: object) -> httpx.Response:
        return await self.client.post(
            "/api/radio/stations", json={"directoryId": directory_id, **body}
        )


@asynccontextmanager
async def running(
    settings: Settings, radios: Radios, reply: bytes = answer(MP3 * 10)
) -> AsyncIterator[Fig]:
    app = create_app(settings)
    app.state.providers = radios.providers(settings, app.state.db)
    async with Net() as net:
        await net.station("radio.example.com", reply)
        app.state.radio_fetcher = net.fetcher
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app),
            base_url="http://testserver",
            headers={"X-Requested-With": "XMLHttpRequest"},
        ) as client:
            yield Fig(app, net, client, radios)


def run(
    settings: Settings,
    radios: Radios,
    test: Callable[[Fig], Coroutine[Any, Any, None]],
    reply: bytes = answer(MP3 * 10),
) -> None:
    async def main() -> None:
        async with asyncio.timeout(20), running(settings, radios, reply) as fig:
            await test(fig)

    asyncio.run(main())


def code(reply: httpx.Response) -> tuple[int, str]:
    return reply.status_code, reply.json()["error"]["code"]


# Searching


def test_search_gives_stations_without_their_addresses(online: Settings) -> None:
    other = entry(2, codec="AAC+", bitrate=0, country="")

    async def test(fig: Fig) -> None:
        reply = await fig.search()
        assert reply.json()["results"] == [
            {
                "directoryId": JAZZ_ID,
                "name": "Example Jazz",
                "kind": "mp3",
                "bitrate": 128,
                "country": "Switzerland",
                "stationId": None,
            },
            {
                "directoryId": other["stationuuid"],
                "name": "Example Station 2",
                "kind": "aac",
                "bitrate": None,
                "country": "",
                "stationId": None,
            },
        ]
        assert "radio.example.com" not in reply.text
        assert "quokka" not in reply.text

    run(online, Radios(JAZZ, other), test)


def test_search_sends_only_the_words(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        await fig.results(f"  {WORDS}  ")
        servers, search = fig.radios.asked
        assert str(servers) == "https://all.api.radio-browser.info/json/servers"
        assert search.scheme == "https"
        assert search.host in (A, B)
        assert search.path == "/json/stations/search"
        assert dict(search.params) == {
            "name": WORDS,
            "hidebroken": "true",
            "order": "clickcount",
            "reverse": "true",
            "limit": "60",
        }

    run(online, Radios(JAZZ), test)


def test_broken_hls_and_unusable_entries_are_left_out(online: Settings) -> None:
    entries = [
        entry(1, hls=1),
        entry(2, lastcheckok=0),
        entry(3, stationuuid="../json/vote/x"),
        entry(4, name=" \u202e\x00 "),
        entry(5, url="file:///etc/passwd", url_resolved=""),
        entry(6, name=None),
        entry(7, name="Sample\x00 \u202eClassical\udcff", country="Swit\nzerland", bitrate="9"),
        entry(8, bitrate=True, codec="OGG"),
        entry(9, bitrate=10**9),
    ]

    async def test(fig: Fig) -> None:
        results = await fig.results()
        assert [(r["name"], r["kind"], r["bitrate"], r["country"]) for r in results] == [
            ("Sample Classical?", "mp3", None, "Switzerland"),
            ("Example Station 8", "other", None, "Switzerland"),
            ("Example Station 9", "mp3", None, "Switzerland"),
        ]

    radios = Radios()
    radios.body = json.dumps([*entries, "nonsense", None]).encode()
    run(online, radios, test)


def test_thirty_results_at_most(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        assert len(await fig.results()) == 30

    run(online, Radios(*(entry(n) for n in range(40))), test)


def test_a_station_in_the_list_says_so(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        added = await fig.add()
        assert added.status_code == 201, added.text
        upper = entry(2, url="HTTP://Radio.Example.com:80/jazz")
        resolved = entry(3, url="http://radio.example.com/list", url_resolved=ADDRESS)
        fig.radios.entries += [upper, resolved, entry(4)]
        found = [r["stationId"] for r in await fig.results()]
        assert found == [added.json()["id"]] * 3 + [None]
        await fig.client.delete(f"/api/radio/stations/{added.json()['id']}")
        assert [r["stationId"] for r in await fig.results()] == [None] * 4

    run(online, Radios(JAZZ), test)


@pytest.mark.parametrize("q", ["", "   ", "\x00", "x" * 101])
def test_the_words_have_1_to_100_characters(online: Settings, q: str) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.search(q)
        assert code(reply) == (400, "bad_request")
        assert "xxx" not in reply.text
        assert fig.radios.asked == []

    run(online, Radios(), test)


def test_radio_off_asks_nobody(settings: Settings) -> None:
    async def test(fig: Fig) -> None:
        assert code(await fig.search()) == (403, "radio_off")
        assert code(await fig.add()) == (403, "radio_off")
        assert fig.radios.asked == []

    run(replace(settings, providers_enabled=False), Radios(JAZZ), test)


# The servers


def test_the_list_of_servers_is_kept_for_a_day() -> None:
    radios = Radios(JAZZ)
    now = [0.0]
    directory = Directory(clock=lambda: now[0])
    seen: list[str] = []

    class Http:
        def get(self, url: str, params: Any = None) -> httpx.Response:
            seen.append(url)
            return radios.handle(
                httpx.Request("GET", httpx.URL(url), headers={"host": httpx.URL(url).host})
            )

    for now[0], lists in ((0.0, 1), (24 * 3600 - 1, 1), (24 * 3600 + 1, 2)):
        directory.search(lambda name: Http(), "jazz")
        assert sum(url.endswith("/json/servers") for url in seen) == lists


def test_only_names_under_the_directory_are_used(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        await fig.results()
        assert fig.radios.hosts == ["all.api.radio-browser.info", A]

    radios = Radios(JAZZ)
    radios.servers = [
        {"name": "radio.example.com"},
        {"name": "api.radio-browser.info.example.com"},
        {"name": "evilapi.radio-browser.info"},
        {"name": "x@de1.api.radio-browser.info"},
        {"name": 7},
        "nonsense",
        {"name": A},
        {"name": A},
    ]
    run(online, radios, test)


def test_a_second_server_is_tried(online: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("random.shuffle", lambda items: None)

    async def test(fig: Fig) -> None:
        assert len(await fig.results()) == 1
        assert fig.radios.hosts == ["all.api.radio-browser.info", A, B]

    radios = Radios(JAZZ)
    radios.down = {A}
    run(online, radios, test)


@pytest.mark.parametrize(
    ("status", "body"),
    [(502, None), (503, None), (429, None), (404, None), (200, b"<html>"), (200, b"{}")],
)
def test_a_directory_that_does_not_answer_says_so(
    online: Settings, status: int, body: bytes | None, caplog: pytest.LogCaptureFixture
) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.search()
        assert code(reply) == (502, "directory_unreachable")
        assert reply.json()["error"]["message"] == (
            "The station directory does not answer. Adding by address still works"
        )
        assert len(fig.radios.searches()) == 2

    radios = Radios(JAZZ)
    radios.status, radios.body = status, body
    with caplog.at_level(logging.DEBUG):
        run(online, radios, test)
    assert "quokka" not in ours(caplog)


def ours(caplog: pytest.LogCaptureFixture) -> str:
    """What the server logs. The test's own client names the address it asks."""
    return "\n".join(r.getMessage() for r in caplog.records if r.name != "httpx")


def test_no_log_line_holds_the_words(online: Settings, caplog: pytest.LogCaptureFixture) -> None:
    async def test(fig: Fig) -> None:
        assert code(await fig.search()) == (502, "directory_unreachable")

    radios = Radios(JAZZ)
    radios.down = {A, B}  # the errors of the transport name the whole address
    with caplog.at_level(logging.DEBUG):
        run(online, radios, test)
    assert "radio directory" in ours(caplog)
    assert "quokka" not in ours(caplog)
    access = logging.getLogger("uvicorn.access")
    line = '127.0.0.1 - "GET /api/radio/search?q=quokka HTTP/1.1" 200'
    record = access.makeRecord(access.name, logging.INFO, "", 0, line, (), None)
    assert not access.filter(record)


def test_one_request_a_second(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        await fig.results()
        assert fig.radios.slept == [1.0]  # the search, after the list of servers
        await fig.results()
        assert fig.radios.slept == [1.0, 1.0]

    run(online, Radios(JAZZ), test)


def test_a_search_that_was_dropped_is_not_sent(online: Settings) -> None:
    """The browser went away while the search waited for its turn."""

    async def test(fig: Fig) -> None:
        await fig.results()
        before = len(fig.radios.asked)
        messages = iter([{"type": "http.request", "body": b"", "more_body": False}])

        async def receive() -> dict[str, Any]:
            return next(messages, {"type": "http.disconnect"})

        async def send(message: Any) -> None:
            pass

        scope = {
            "type": "http",
            "method": "GET",
            "path": "/api/radio/search",
            "query_string": b"q=jazz",
            "headers": [(b"host", b"testserver")],
            "client": ("127.0.0.1", 1),
            "scheme": "http",
            "server": ("testserver", 80),
        }
        await fig.app(scope, receive, send)
        assert len(fig.radios.asked) == before

    run(online, Radios(JAZZ), test)


# Adding


def test_adding_asks_by_id_and_tries_the_address(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.add()
        assert reply.status_code == 201, reply.text
        station = reply.json()
        assert station == {"id": station["id"], "name": "On Air", "kind": "mp3", "bitrate": None}
        assert "radio.example.com" not in reply.text
        (asked,) = fig.radios.searches()
        assert (asked.path, dict(asked.params)) == ("/json/stations/byuuid", {"uuids": JAZZ_ID})
        assert fig.net.requests[0].startswith(b"GET /jazz ")

    run(online, Radios(JAZZ), test, answer(MP3 * 10, "audio/mpeg", "icy-name: On Air"))


@pytest.mark.parametrize(("body", "name"), [({}, "Example Jazz"), ({"name": "Mine"}, "Mine")])
def test_the_name_is_the_directorys_without_another(
    online: Settings, body: dict[str, str], name: str
) -> None:
    async def test(fig: Fig) -> None:
        assert (await fig.add(**body)).json()["name"] == name

    run(online, Radios(JAZZ), test)


def test_an_added_station_is_tried_like_any_other(online: Settings) -> None:
    private = entry(stationuuid=CLASSICAL_ID, url="http://127.0.0.1/secret")

    async def test(fig: Fig) -> None:
        reply = await fig.add(CLASSICAL_ID)
        assert code(reply) == (400, "not_allowed")
        assert "127.0.0.1" not in reply.text
        assert code(await fig.add()) == (400, "not_a_stream")
        assert (await fig.client.get("/api/radio/stations")).json() == {"stations": []}

    run(online, Radios(JAZZ, private), test, answer(b"<html>", "text/html"))


def test_adding_what_the_directory_does_not_give(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        assert code(await fig.add(CLASSICAL_ID)) == (404, "not_found")
        fig.radios.down = {A, B}
        assert code(await fig.add()) == (502, "directory_unreachable")

    run(online, Radios(JAZZ), test)


@pytest.mark.parametrize("bad", ["abc", "", 7, None, [JAZZ_ID], f"{JAZZ_ID}&x=1", f"{JAZZ_ID}\n"])
def test_an_id_is_only_ever_a_uuid(online: Settings, bad: object) -> None:
    async def test(fig: Fig) -> None:
        assert code(await fig.add(bad)) == (400, "bad_request")
        assert fig.radios.asked == []

    run(online, Radios(JAZZ), test)


def test_an_address_and_an_id_are_one_too_many(online: Settings) -> None:
    async def test(fig: Fig) -> None:
        reply = await fig.add(address=ADDRESS)
        assert code(reply) == (400, "bad_request")
        assert "radio.example.com" not in reply.text
        assert fig.radios.asked == []

    run(online, Radios(JAZZ), test)
