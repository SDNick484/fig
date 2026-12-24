"""A stand-in for the network that answers only what a test recorded.

Use the `recorded` fixture: it fails the test on any other request.

    recorded.add("https://example.com/a?b=1", {"ok": True})
    recorded.add("https://example.com/cover", Path("cover.jpg"), status=200)
    result = PROVIDER.fetch(query, recorded.http())

Adding one URL again queues the next answer, and the last one repeats.
"""

import json
import socket
from pathlib import Path
from typing import Any

import httpx
import pytest

from fig.providers.http import Limits, ProviderHttp, PublicOnlyTransport

# Any globally routable address does. Nothing connects to it.
PUBLIC_ADDRESS = "1.1.1.1"
_TYPES = {".json": "application/json", ".jpg": "image/jpeg", ".png": "image/png"}


def _key(url: httpx.URL) -> tuple[str, str, str, tuple[tuple[str, str], ...]]:
    return (url.scheme, url.host, url.path, tuple(sorted(url.params.multi_items())))


class Recorded(httpx.BaseTransport):
    def __init__(self) -> None:
        self._answers: dict[object, list[Any]] = {}
        self.requests: list[httpx.Request] = []  # as they reached the wire
        self.urls: list[str] = []  # with the host's name, not its address
        self.unexpected: list[str] = []
        self.addresses: dict[str, list[str]] = {}  # by host, for DNS answers

    def add(
        self,
        url: str,
        body: bytes | Path | dict[str, Any] | list[Any] | Exception = b"",
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        answer = (body, status, headers or {})
        self._answers.setdefault(_key(httpx.URL(url)), []).append(answer)

    def resolve(self, host: str, port: int, **_: object) -> list[tuple[Any, ...]]:
        addresses = self.addresses.get(host)
        if addresses is None:
            literal = host.replace(".", "").isdigit() or ":" in host
            addresses = [host if literal else PUBLIC_ADDRESS]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port)) for a in addresses]

    def http(
        self, name: str = "test", min_interval: float = 0.0, limits: Limits | None = None
    ) -> ProviderHttp:
        transport = PublicOnlyTransport(self, self.resolve)
        return ProviderHttp(transport, limits or Limits(), name, min_interval)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = httpx.URL(f"https://{request.headers['host']}").host
        url = request.url.copy_with(host=host)
        self.requests.append(request)
        self.urls.append(str(url))
        answers = self._answers.get(_key(url))
        if not answers:
            self.unexpected.append(str(url))
            pytest.fail(f"a request that was not recorded: {url}")  # not an Exception
        body, status, headers = answers.pop(0) if len(answers) > 1 else answers[0]
        if isinstance(body, Exception):
            raise body
        if isinstance(body, Path):
            headers = {"content-type": _TYPES.get(body.suffix, "text/plain"), **headers}
            body = body.read_bytes()
        elif not isinstance(body, bytes):
            headers = {"content-type": "application/json", **headers}
            body = json.dumps(body).encode()
        return httpx.Response(status, headers=headers, stream=httpx.ByteStream(body))
