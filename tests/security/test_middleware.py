import asyncio
import logging
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.types import Message, Scope
from starlette.websockets import WebSocketDisconnect

from fig.app import create_app
from fig.config import Settings
from tests.factories import make_profile
from tests.security.conftest import AUDIENCE, CERTS_URL, EMAIL, TEAM, CertsServer, MakeToken

LOOPBACK = "127.0.0.1"
type Headers = list[tuple[bytes, bytes]]


@pytest.fixture(autouse=True)
def network(monkeypatch: pytest.MonkeyPatch, certs: CertsServer) -> None:
    """The app's own requests reach the made-up certificate URL and nothing else."""

    async def handle(self: object, request: httpx.Request) -> httpx.Response:
        return await certs.answer(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)


@pytest.fixture
def web(tmp_path: Path) -> Path:
    build = tmp_path / "dist"
    build.mkdir()
    (build / "index.html").write_text("<!doctype html><title>shell</title>")
    (build / "app.js").write_text("console.log(1)")
    return build


@pytest.fixture
def access_app(settings: Settings, web: Path) -> FastAPI:
    return with_probe(
        create_app(
            replace(settings, access_team_domain=TEAM, access_audience=AUDIENCE, web_dir=web)
        )
    )


@pytest.fixture
def away(access_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(access_app) as client:
        yield client


@pytest.fixture
def home(settings: Settings, web: Path) -> Iterator[TestClient]:
    with TestClient(with_probe(create_app(replace(settings, web_dir=web)))) as client:
        yield client


def with_probe(app: FastAPI) -> FastAPI:
    @app.api_route("/api/test/state", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    def state(request: Request) -> dict[str, Any]:
        return {"tunnel": request.state.via_tunnel, "email": request.state.access_email}

    @app.get("/api/test/broken")
    def broken() -> None:
        raise RuntimeError("private detail")

    return app


def tunnel(token: str | None = None) -> dict[str, str]:
    headers = {"Cf-Ray": "0123456789abcdef-SJC", "Cf-Connecting-Ip": "192.0.2.7"}
    return headers if token is None else {**headers, "Cf-Access-Jwt-Assertion": token}


def refused(response: httpx.Response, status: int = 403) -> bool:
    error = response.json()["error"]
    assert set(error) == {"code", "message"}
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    return bool(response.status_code == status)


# Tunnel and local requests


def test_a_local_request(home: TestClient, away: TestClient) -> None:
    for client in (home, away):
        assert client.get("/api/test/state").json() == {"tunnel": False, "email": None}


def test_a_valid_tunnel_request(
    away: TestClient, make_token: MakeToken, certs: CertsServer
) -> None:
    for _ in range(3):
        response = away.get("/api/test/state", headers=tunnel(make_token()))
        assert response.json() == {"tunnel": True, "email": EMAIL}
    assert certs.urls == [CERTS_URL]


@pytest.mark.parametrize(
    "name",
    [
        "Cf-Ray",
        "CF-CONNECTING-IP",
        "cf-visitor",
        "Cf-Anything-New",
        "CDN-Loop",
        "Cf-Access-Authenticated-User-Email",
    ],
)
def test_any_cloudflare_header_needs_a_token(
    home: TestClient, away: TestClient, make_token: MakeToken, name: str
) -> None:
    for client in (home, away):
        for value in (EMAIL, ""):
            assert refused(client.get("/api/test/state", headers={name: value}))
    headers = {name: "x", "Cf-Access-Jwt-Assertion": make_token()}
    assert away.get("/api/test/state", headers=headers).json()["email"] == EMAIL


def test_the_email_comes_from_the_token_alone(away: TestClient, make_token: MakeToken) -> None:
    headers = {**tunnel(make_token()), "Cf-Access-Authenticated-User-Email": "sam@example.com"}
    assert away.get("/api/test/state", headers=headers).json()["email"] == EMAIL


def test_a_cookie_is_neither_a_tunnel_sign_nor_a_token(
    away: TestClient, make_token: MakeToken
) -> None:
    cookie = {"Cookie": f"CF_Authorization={make_token()}"}
    assert away.get("/api/test/state", headers=cookie).json() == {"tunnel": False, "email": None}
    assert refused(away.get("/api/test/state", headers={**tunnel(), **cookie}))


def test_refused_tokens(
    away: TestClient, make_token: MakeToken, other_key: rsa.RSAPrivateKey
) -> None:
    tokens = {
        "missing": None,
        "empty": "",
        "garbage": "a.b.c",
        "expired": make_token(exp=1),
        "wrong audience": make_token(aud=["another"]),
        "wrong issuer": make_token(iss="https://other.example.com"),
        "wrong key": make_token(key=other_key),
        "unknown key": make_token(kid="key-9"),
        "algorithm none": make_token(key=None, algorithm="none"),
    }
    answers = set()
    for name, token in tokens.items():
        response = away.get("/api/test/state", headers=tunnel(token))
        assert refused(response), name
        answers.add(response.text)
    assert len(answers) == 1  # nobody learns which check failed


def test_two_tokens_are_refused(away: TestClient, make_token: MakeToken) -> None:
    good = make_token()
    pairs = [(good, good), (good, "x"), ("x", good), (good, "")]
    for pair in pairs:
        headers = [("Cf-Access-Jwt-Assertion", pair[0]), ("cf-access-jwt-assertion", pair[1])]
        assert refused(away.get("/api/test/state", headers=headers))
    joined = {"Cf-Access-Jwt-Assertion": f"{good}, {good}"}
    assert refused(away.get("/api/test/state", headers=joined))


def test_without_access_settings_no_tunnel_request_passes(
    home: TestClient, make_token: MakeToken, certs: CertsServer
) -> None:
    assert refused(home.get("/api/test/state", headers=tunnel(make_token())))
    assert certs.urls == []


def test_when_no_keys_can_be_fetched(
    away: TestClient, make_token: MakeToken, certs: CertsServer
) -> None:
    certs.error = httpx.ConnectError("unreachable")
    response = away.get("/api/test/state", headers=tunnel(make_token()))
    assert refused(response, 503)
    assert response.json()["error"]["code"] == "unavailable"
    assert away.get("/api/test/state").status_code == 200


@pytest.mark.parametrize("path", ["/", "/app.js", "/api/health", "/api/nothing", "/some/page"])
def test_every_path_is_covered(home: TestClient, away: TestClient, path: str) -> None:
    for client in (home, away):
        assert refused(client.get(path, headers=tunnel()))
        assert refused(client.get(path, headers={"Host": "other.example.com"}), 400)
        assert refused(client.post(path))
        assert "content-security-policy" in client.get(path).headers


def test_the_log_names_the_check_and_no_secrets(
    away: TestClient, make_token: MakeToken, caplog: pytest.LogCaptureFixture
) -> None:
    token = make_token(aud=["another"])
    with caplog.at_level(logging.DEBUG):
        away.get("/api/test/state?q=words", headers=tunnel(token))
        away.get("/api/%0Aforged", headers=tunnel())
        away.get("/api/test/state", headers=tunnel(make_token()))
    text = "\n".join(
        record.getMessage() for record in caplog.records if record.name.startswith("fig.")
    )
    assert "InvalidAudience" in text
    assert "/api/test/state" in text
    assert "\nforged" not in text
    everything = caplog.text
    assert token.split(".")[2] not in everything
    assert token.split(".")[1] not in everything
    assert EMAIL not in everything


# Host


@pytest.mark.parametrize(
    ("allowed", "host"),
    [
        ("fig.example.com", "fig.example.com"),
        ("fig.example.com", "FIG.Example.com:8080"),
        ("Fig.Example.com:8080", "fig.example.com"),
        ("192.0.2.5", "192.0.2.5:80"),
        ("2001:db8::5", "[2001:db8::5]:8080"),
        ("[2001:db8::5]", "[2001:DB8:0::5]"),
        ("::1", "[::1]"),
    ],
)
def test_allowed_hosts(settings: Settings, allowed: str, host: str) -> None:
    client = TestClient(create_app(replace(settings, allowed_hosts=["other", allowed])))
    assert client.get("/api/health", headers={"Host": host}).status_code == 200


@pytest.mark.parametrize(
    "host",
    [
        "",
        "other.example.com",
        "testserver.example.com",
        "nottestserver",
        "testserver.",
        "testserver:x",
        "testserver:80:80",
        "testserver@other.example.com",
        "alex@testserver",
        "testserver/",
        "testserver, other.example.com",
        "[testserver]",
        "[::1",
        "[]",
        "::1",
        "[2001:db8::6]",
        "\xe9",
    ],
)
def test_refused_hosts(settings: Settings, host: str) -> None:
    app = create_app(replace(settings, allowed_hosts=["testserver", "2001:db8::5"]))
    assert ask(app, headers=[(b"host", host.encode("latin-1"))])[0] == 400


def test_a_missing_or_repeated_host(app: FastAPI) -> None:
    assert ask(app, headers=[(b"host", b"testserver")])[0] == 200
    assert ask(app, headers=[])[0] == 400
    assert ask(app, headers=[(b"host", b"testserver"), (b"Host", b"testserver")])[0] == 400


@pytest.mark.parametrize("entry", ["*", "*.example.com", "https://fig.example.com", "a b", "[x]"])
def test_an_allowed_host_that_is_not_a_host_name(settings: Settings, entry: str) -> None:
    with pytest.raises(ValueError, match="FIG_ALLOWED_HOSTS"):
        create_app(replace(settings, allowed_hosts=["testserver", entry]))


def test_the_containers_own_health_check(app: FastAPI) -> None:
    other: Headers = [(b"host", b"127.0.0.1:8080")]
    for peer in (LOOPBACK, "127.0.0.9", "::1", "::ffff:127.0.0.1"):
        assert ask(app, headers=other, peer=peer)[0] == 200
    for peer in ("192.0.2.9", "::ffff:192.0.2.9", "testclient", None):
        assert ask(app, headers=other, peer=peer)[0] == 400
    for path in ("/api/tracks", "/api/health/", "/api//health", "/"):
        assert ask(app, path=path, headers=other, peer=LOOPBACK)[0] == 400
    for method in ("HEAD", "POST", "OPTIONS"):
        assert ask(app, method=method, headers=other, peer=LOOPBACK)[0] == 400


def test_the_health_check_is_exempt_from_the_host_rule_only(access_app: FastAPI) -> None:
    # A tunnel that runs on the same machine also connects from loopback.
    headers = [(b"host", b"other.example.com"), (b"cf-ray", b"1")]
    assert ask(access_app, headers=headers, peer=LOOPBACK)[0] == 403


# Changes


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "PROPFIND", "get"])
def test_a_change_needs_the_header(
    home: TestClient, away: TestClient, make_token: MakeToken, method: str
) -> None:
    app = home.app
    host = (b"host", b"testserver")
    wanted = (b"X-Requested-With", b"XMLHttpRequest")
    assert ask(app, method=method, path="/api/test/state", headers=[host])[0] == 403
    for wrong in ([(b"x-requested-with", b"fetch")], [wanted, wanted]):
        assert ask(app, method=method, path="/api/test/state", headers=[host, *wrong])[0] == 403
    allowed = ask(app, method=method, path="/api/test/state", headers=[host, wanted])[0]
    assert allowed == (200 if method in ("POST", "PUT", "PATCH", "DELETE") else 405)
    assert refused(away.request("POST", "/api/test/state", headers=tunnel(make_token())))


def test_reads_do_not_need_the_header_and_no_origin_is_allowed(home: TestClient) -> None:
    preflight = {
        "Origin": "https://other.example.com",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "x-requested-with",
    }
    for method in ("GET", "HEAD", "OPTIONS"):
        response = home.request(method, "/api/test/state", headers=preflight)
        assert response.status_code in (200, 405)
        assert not [name for name in response.headers if name.startswith("access-control-")]


# Responses


def test_the_security_headers(home: TestClient) -> None:
    for path in ("/", "/app.js", "/api/health", "/api/nothing"):
        headers = home.get(path).headers
        policy = dict(
            (name, rest)
            for name, _, rest in (
                part.strip().partition(" ")
                for part in headers["content-security-policy"].split(";")
            )
        )
        assert policy["default-src"] == "'self'"
        assert policy["script-src"] == policy["style-src"] == "'self'"
        assert policy["img-src"] == policy["connect-src"] == "'self'"
        assert policy["media-src"] == "'self' blob:"
        assert policy["frame-ancestors"] == policy["object-src"] == policy["base-uri"] == "'none'"
        assert "unsafe" not in headers["content-security-policy"]
        assert headers["x-content-type-options"] == "nosniff"
        assert headers["referrer-policy"] == "no-referrer"


def test_an_unexpected_error_carries_them_too(settings: Settings) -> None:
    client = TestClient(with_probe(create_app(settings)), raise_server_exceptions=False)
    response = client.get("/api/test/broken")
    assert refused(response, 500)
    assert response.json()["error"]["code"] == "internal"
    assert "private" not in response.text
    with pytest.raises(RuntimeError):  # and the server still logs it
        TestClient(client.app).get("/api/test/broken")


def test_websockets_are_refused(home: TestClient) -> None:
    with pytest.raises(WebSocketDisconnect), home.websocket_connect("/api/health"):
        pass


def test_streams_pass_through_untouched(app: FastAPI) -> None:
    """Parts are sent as they are made, and the app sees the client leave."""
    seen: list[Message] = []
    sent: list[Message] = []

    async def stream(scope: Scope, receive: Callable[[], Any], send: Callable[..., Any]) -> None:
        start = {"type": "http.response.start", "status": 206, "headers": [(b"a", b"b")]}
        await send(start)
        await send({"type": "http.response.body", "body": b"one", "more_body": True})
        assert sent[-1]["body"] == b"one"
        seen.append(await receive())

    async def receive() -> Message:
        return {"type": "http.disconnect"}

    async def send(message: Message) -> None:
        sent.append(message)

    app.router.default = stream
    asyncio.run(app(http_scope(path="/audio", headers=[(b"host", b"testserver")]), receive, send))
    assert seen == [{"type": "http.disconnect"}]
    assert sent[0]["status"] == 206
    assert (b"a", b"b") in sent[0]["headers"]


# Startup


def test_bad_access_settings_stop_the_start(settings: Settings) -> None:
    with pytest.raises(ValueError, match="FIG_ACCESS_AUDIENCE"):
        create_app(replace(settings, access_team_domain=TEAM))
    with pytest.raises(ValueError, match="FIG_ACCESS_TEAM_DOMAIN"):
        create_app(
            replace(settings, access_team_domain=f"https://{TEAM}", access_audience=AUDIENCE)
        )


def http_scope(
    *, method: str = "GET", path: str = "/api/health", headers: Headers, peer: str | None = None
) -> dict[str, Any]:
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "scheme": "http",
        "method": method,
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "client": None if peer is None else (peer, 50000),
        "server": ("192.0.2.5", 8080),
    }


def ask(app: Any, **request: Any) -> tuple[int, bytes]:
    """Send a request that an HTTP client would refuse to send."""
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    asyncio.run(app(http_scope(**request), receive, send))
    return sent[0]["status"], b"".join(message.get("body", b"") for message in sent[1:])


# What routes do with it


def test_the_device_cookie_is_secure_through_the_tunnel(
    access_app: FastAPI, make_token: MakeToken
) -> None:
    with access_app.state.db.write() as conn:
        who = {"X-Fig-Profile": str(make_profile(conn))}
    with TestClient(access_app, base_url="https://testserver") as client:
        away = client.get("/api/device/state", headers={**who, **tunnel(make_token())})
        home = client.get("/api/device/state", headers=who)
    assert (away.status_code, home.status_code) == (200, 200)
    assert "secure" in away.headers["set-cookie"].lower().split("; ")
    assert "secure" not in home.headers["set-cookie"].lower().split("; ")
