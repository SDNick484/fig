"""A fake fig, built to the plan's "Shared contracts", and the service in front of it."""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import asynccontextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import anyio
import httpx2
import jwt
import pytest
import uvicorn
from cryptography.hazmat.primitives.asymmetric import rsa
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

from fig_mcp import remote
from fig_mcp.http import build_service

SECRET = "0123456789abcdef" * 4
TEAM = "example.cloudflareaccess.com"
AUDIENCE = "fig-mcp-audience"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


# The shared tests rely on this one too.
@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


def make_track(track_id: int, **changes: Any) -> dict[str, Any]:
    stats = {"playCount": 0, "skipCount": 0, "score": None, "rating": None, "firstPlayed": None, "lastPlayed": None}
    track = {
        "id": track_id,
        "title": f"Song {track_id}",
        "artist": "The Placeholders",
        "albumArtist": "The Placeholders",
        "album": "Sample Tones",
        "year": 1999,
        "genre": "",
        "composer": "",
        "trackNo": track_id,
        "discNo": None,
        "lengthMs": 245_400,
        "codec": "flac",
        "bitrate": None,
        "missing": False,
    }
    return track | changes | {"stats": stats | changes.get("stats", {})}


class FakeFig:
    """Profile 1 is Alex and profile 2 is Sam. Each has plays and playlists that name them."""

    make_track = staticmethod(make_track)

    def __init__(self) -> None:
        self.secret = SECRET
        self.emails = {"alex@example.com": 1, "sam@example.com": 2}
        self.tracks = {i: make_track(i) for i in range(1, 251)}
        self.owners = {1: "Alex", 2: "Sam"}
        self.playlists: dict[int, list[dict[str, Any]]] = {
            1: [
                {"id": 11, "name": "Alex mix", "kind": "static", "trackIds": [3, 1, 3]},
                {"id": 12, "name": "Alex smart", "kind": "smart", "trackIds": list(range(1, 251)), "sort": "random"},
            ],
            2: [{"id": 21, "name": "Sam mix", "kind": "static", "trackIds": [5]}],
        }
        self.requests: list[tuple[str, str, dict[str, str], Any]] = []
        self.answers: dict[str, tuple[int, Any]] = {}  # by path, in place of the real one
        self.drop: set[str] = set()  # paths whose requests are taken and never answered
        self.together: threading.Barrier | None = None  # holds requests until as many have come
        fig = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args: object) -> None:
                pass

            def do_GET(self) -> None:
                fig._serve(self, None)

            def do_POST(self) -> None:
                fig._serve(self, json.loads(self.rfile.read(int(self.headers["Content-Length"]))))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True).start()

    def stop(self) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    def sent(self, path: str) -> list[Any]:
        """The bodies, or the queries, of the requests to a path."""
        return [body for _, asked, _, body in self.requests if asked == path]

    def _serve(self, handler: BaseHTTPRequestHandler, body: Any) -> None:
        path, _, query = handler.path.partition("?")
        headers = {name.lower(): value for name, value in handler.headers.items()}
        if body is None:
            body = dict(urllib.parse.parse_qsl(query))
        self.requests.append((handler.command, path, headers, body))
        if self.together is not None:
            self.together.wait(timeout=10)
        if path in self.drop:
            handler.close_connection = True
            return
        status, answer = self.answers.get(path) or self._answer(handler.command, path, headers, body)
        data = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        handler.send_response(status)
        if status == 302:
            handler.send_header("Location", f"{self.url}/elsewhere")
        handler.send_header("Content-Length", str(len(data)))
        handler.end_headers()
        handler.wfile.write(data)

    def _answer(self, method: str, path: str, headers: dict[str, str], body: Any) -> tuple[int, Any]:
        def refuse(status: int, message: str) -> tuple[int, Any]:
            return status, {"error": {"code": "refused", "message": message}}

        if path == "/api/health":
            return 200, {"database": "ok"}
        if method == "POST" and headers.get("x-requested-with") != "XMLHttpRequest":
            return refuse(403, "This request is not allowed")
        if path == "/api/mcp/profile":
            if headers.get("x-fig-mcp-secret") != self.secret:
                return refuse(403, "This request is not allowed")
            found = self.emails.get(body["email"])
            if found is None:
                return refuse(404, "No profile has that email")
            return 200, {"profileId": found, "name": self.owners[found]}

        profile_id = int(headers.get("x-fig-profile", "0"))
        if profile_id not in self.owners:
            return refuse(400, "X-Fig-Profile must name an existing profile")
        mine = self.playlists[profile_id]
        one = next((p for p in mine if path.split("/")[3:4] == [str(p["id"])]), None)
        if path == "/api/search":
            page = list(self.tracks.values())[body["offset"] : body["offset"] + body["limit"]]
            return 200, {"total": len(self.tracks), "tracks": [self._track(t["id"], profile_id) for t in page]}
        if path == "/api/tracks":
            ids = [int(i) for i in body["ids"].split(",")]
            return 200, {"tracks": [self._track(i, profile_id) for i in ids if i in self.tracks]}
        if path == "/api/history":
            played = {"at": 1_700_000_000, "plays": 7, "trackId": 4, "artist": "", "album": ""}
            return 200, {"total": 1, "items": [played | {"title": f"Played by {self.owners[profile_id]}"}]}
        if path == "/api/playlists" and method == "GET":
            shown = ("id", "name", "kind")
            return 200, {
                "playlists": [
                    {name: p[name] for name in shown}
                    | {"revision": 1, "trackCount": 0 if p["kind"] == "smart" else len(p["trackIds"])}
                    for p in mine
                ]
            }
        if path == "/api/playlists":
            mine.append({"id": 90 + len(mine), "kind": "static", **body})
            return 200, {"id": mine[-1]["id"], "revision": 1}
        if one is None:
            return refuse(404, "No such playlist")
        if path.startswith("/api/playlists/"):
            ids = [] if one["kind"] == "smart" else one["trackIds"]
            return 200, {"id": one["id"], "name": one["name"], "kind": one["kind"], "revision": 1, "trackIds": ids}
        if path.endswith("/tracks"):
            return 200, {"trackIds": one["trackIds"]}
        return 200, {"id": one["id"], "name": one["name"], "revision": 1, "rules": {"sort": one["sort"]}}

    def _track(self, track_id: int, profile_id: int) -> dict[str, Any]:
        """Alex played everything 100 times, and Sam 200 times."""
        track = self.tracks[track_id]
        return track | {"stats": {**track["stats"], "playCount": profile_id * 100}}


@pytest.fixture
def fig() -> Iterator[FakeFig]:
    fake = FakeFig()
    yield fake
    fake.stop()


@pytest.fixture
def env(fig: FakeFig) -> dict[str, str]:
    return {
        "FIG_URL": fig.url,
        "FIG_MCP_SECRET": SECRET,
        "FIG_MCP_WRITES": "playlists",
        "CF_ACCESS_TEAM_DOMAIN": TEAM,
        "CF_ACCESS_AUD": AUDIENCE,
    }


@pytest.fixture
def sign_in() -> Callable[..., str]:
    """Makes the assertion that Access would add for an email, or for other claims."""

    def assertion(email: str | None = None, **claims: object) -> str:
        now = int(time.time())
        every = {"iss": f"https://{TEAM}", "aud": [AUDIENCE], "iat": now, "exp": now + 300, "email": email, **claims}
        return jwt.encode({name: v for name, v in every.items() if v is not None}, KEY, algorithm="RS256")

    return assertion


class Running:
    def __init__(self, url: str) -> None:
        self.url = url

    def client(self, assertion: str) -> Client:
        http = httpx2.AsyncClient(headers={remote.ACCESS_HEADER: assertion})
        return Client(streamable_http_client(f"{self.url}/mcp", http_client=http))


@pytest.fixture
def running(env: dict[str, str]) -> Callable[..., Any]:
    """Runs the service for real, with these settings on top of the usual ones."""

    async def public_key(_token: str) -> object:
        return KEY.public_key()

    @asynccontextmanager
    async def run(**settings: str) -> AsyncIterator[Running]:
        service = build_service(env | settings)
        assert service.config.access is not None
        verifier = remote.AccessVerifier(service.config.access, public_key)
        app = remote.build_app(service.server, service.config, verifier, health_check=service.health_check)
        server = uvicorn.Server(uvicorn.Config(app, **remote.uvicorn_settings(service.config) | {"port": 0}))
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(server.serve)
            while not server.started:
                await anyio.sleep(0.01)
            yield Running(f"http://127.0.0.1:{server.servers[0].sockets[0].getsockname()[1]}")
            server.should_exit = True

    return run
