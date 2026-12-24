"""ListenBrainz as its documentation describes it, on the other side of a fake network.

It refuses what they would refuse, and fails the test for a request that fig must not make.
`script` holds what goes wrong with the next requests, one entry each:

- None: nothing goes wrong
- a number: that status, and nothing is stored
- an exception: raised before the request arrives
- Dropped(...): the listens are stored, and then the connection breaks
"""

import json
import socket
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

from fig.listenbrainz.client import ListenBrainz
from fig.providers.http import USER_AGENT, Limits, ProviderHttp, PublicOnlyTransport

HOST = "api.listenbrainz.org"
# Easy to search for in everything a test puts out.
TOKEN_A = "aaaaaaaa-SECRET-aaaa"
TOKEN_B = "bbbbbbbb-SECRET-bbbb"


@dataclass
class Dropped:
    error: Exception = field(default_factory=lambda: httpx.ReadError("connection reset"))


def _problems(listen: dict[str, Any]) -> bool:
    track = listen["track_metadata"]
    return (
        type(listen["listened_at"]) is not int
        or listen["listened_at"] < 1033430400
        or not track["artist_name"].strip()
        or not track["track_name"].strip()
        or len(json.dumps(listen, ensure_ascii=False).encode()) > 10240 + 200
    )


class FakeListenBrainz(httpx.BaseTransport):
    def __init__(self) -> None:
        self.accounts = {TOKEN_A: "alex_lb", TOKEN_B: "sam_lb"}
        self.script: list[int | Exception | Dropped | None] = []
        self.headers: dict[str, str] = {}
        self.bad_titles: set[str] = set()
        self.during: Callable[[], None] = lambda: None  # while a request is on its way
        self.stored: list[tuple[str, dict[str, Any]]] = []  # by account
        self.requests: list[tuple[str, dict[str, str], bytes]] = []  # path, headers, body
        self._slept: list[float] = []  # without waiting
        self.batches: list[int] = []  # the listens in each submission, refused ones too

    def client(self, limits: Limits | None = None, enabled: bool = True) -> ListenBrainz:
        limits = limits or Limits(clock=lambda: sum(self._slept), sleep=self._slept.append)
        transport = PublicOnlyTransport(self, self._resolve)
        return ListenBrainz(ProviderHttp(transport, limits, "listenbrainz", enabled=enabled))

    def titles(self, account: str) -> list[str]:
        return [
            listen["track_metadata"]["track_name"]
            for name, listen in self.stored
            if name == account
        ]

    @staticmethod
    def _resolve(host: str, port: int, **_: object) -> list[tuple[Any, ...]]:
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", port))]

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        if request.headers["host"] != HOST or request.headers["user-agent"] != USER_AGENT:
            pytest.fail("a request to another host, or without fig's name")
        self.requests.append((request.url.path, dict(request.headers), request.read()))
        during, self.during = self.during, lambda: None
        during()
        trouble = self.script.pop(0) if self.script else None
        if isinstance(trouble, Exception):
            raise trouble
        if isinstance(trouble, int):
            return self._answer(trouble, {"error": "scripted"})
        name = self.accounts.get(request.headers["authorization"].removeprefix("Token "))
        match request.method, request.url.path:
            case "GET", "/1/validate-token":
                if name is None:
                    return self._answer(200, {"code": 200, "valid": False, "message": "no"})
                return self._answer(200, {"code": 200, "valid": True, "user_name": name})
            case "POST", "/1/submit-listens":
                answer = self._submit(name, json.loads(request.content))
                if isinstance(trouble, Dropped):
                    raise trouble.error
                return answer
        pytest.fail(f"an unknown request: {request.method} {request.url.path}")

    def _submit(self, name: str | None, body: dict[str, Any]) -> httpx.Response:
        if name is None:
            return self._answer(401, {"error": "Invalid authorization token."})
        listens = body["payload"]
        self.batches.append(len(listens))
        if not 1 <= len(listens) <= 1000 or (body["listen_type"] == "single") != (
            len(listens) == 1
        ):
            pytest.fail("a batch that they never take")
        if any(
            _problems(one) or one["track_metadata"]["track_name"] in self.bad_titles
            for one in listens
        ):
            return self._answer(400, {"error": "Invalid listen"})
        self.stored += [(name, listen) for listen in listens]
        return self._answer(200, {"status": "ok"})

    def _answer(self, status: int, body: dict[str, Any]) -> httpx.Response:
        content = json.dumps(body).encode()
        return httpx.Response(status, headers=self.headers, stream=httpx.ByteStream(content))
