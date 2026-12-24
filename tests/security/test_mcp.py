"""POST /api/mcp/profile: who has this email, for the MCP service only."""

import logging
from collections.abc import Iterator
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from tests.security.conftest import AUDIENCE, TEAM, CertsServer, MakeToken

SECRET = "made-up-secret-" + "x" * 30
EMAIL = "alex@example.com"
PATH = "/api/mcp/profile"
CHANGE = {"X-Requested-With": "XMLHttpRequest"}
RIGHT = {**CHANGE, "X-Fig-Mcp-Secret": SECRET}


@pytest.fixture(autouse=True)
def network(monkeypatch: pytest.MonkeyPatch, certs: CertsServer) -> None:
    async def handle(self: object, request: httpx.Request) -> httpx.Response:
        return await certs.answer(request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle)


@pytest.fixture
def web(settings: Settings) -> Iterator[TestClient]:
    app = create_app(
        replace(settings, mcp_secret=SECRET, access_team_domain=TEAM, access_audience=AUDIENCE)
    )
    with app.state.db.write() as conn:
        conn.execute(
            "INSERT INTO profiles (name, color, email, created_at) VALUES (?, ?, ?, 0)",
            ("Alex", "#4f9a94", EMAIL),
        )
    with TestClient(app) as client:
        yield client


def quiet(reply: httpx.Response, logs: str) -> None:
    """Neither the email nor the secret is in the answer or in a log."""
    for private in (EMAIL, "nobody@example.com", SECRET, "made-up"):
        assert private not in reply.text, reply.text
        assert private not in logs, logs


def test_the_profile_of_an_email_in_any_case(
    web: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    reply = web.post(PATH, json={"email": " ALEX@Example.com "}, headers=RIGHT)
    assert (reply.status_code, reply.json()) == (200, {"profileId": 1, "name": "Alex"})
    quiet(reply, caplog.text)


@pytest.mark.parametrize(
    "headers",
    [
        CHANGE,
        {**CHANGE, "X-Fig-Mcp-Secret": ""},
        {**CHANGE, "X-Fig-Mcp-Secret": SECRET[:-1]},
        {**CHANGE, "X-Fig-Mcp-Secret": SECRET + "x"},
        [*RIGHT.items(), ("X-Fig-Mcp-Secret", SECRET)],
    ],
)
def test_a_wrong_or_missing_secret(
    web: TestClient, caplog: pytest.LogCaptureFixture, headers: object
) -> None:
    caplog.set_level(logging.DEBUG)
    for body in (f'{{"email": "{EMAIL}"}}', f'{{"email": "{EMAIL}"', "[]"):
        reply = web.post(PATH, content=body, headers=headers)
        assert (reply.status_code, reply.json()["error"]["code"]) == (403, "forbidden")
        quiet(reply, caplog.text)


def test_it_is_compared_in_constant_time(web: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    compared = []

    def compare(a: bytes, b: bytes) -> bool:
        compared.append((a, b))
        return False

    monkeypatch.setattr("hmac.compare_digest", compare)
    assert web.post(PATH, json={"email": EMAIL}, headers=RIGHT).status_code == 403
    assert compared == [(SECRET.encode(), SECRET.encode())]


def test_an_unknown_email(web: TestClient, caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    reply = web.post(PATH, json={"email": "nobody@example.com"}, headers=RIGHT)
    assert (reply.status_code, reply.json()["error"]["code"]) == (404, "not_found")
    quiet(reply, caplog.text)


@pytest.mark.parametrize(
    "body",
    [
        "",
        f'{{"email": "{EMAIL}"',
        f'"{EMAIL}"',
        f'["{EMAIL}"]',
        "{}",
        '{"email": null}',
        '{"email": ""}',
        '{"email": 1}',
        f'{{"email": ["{EMAIL}"]}}',
        '{"email": "made-up"}',
        '{"email": "made-up\\ud800@example.com"}',
        f'{{"{EMAIL}": 1}}',
        "[" * 100_000,
        b"\xff" + EMAIL.encode(),
    ],
)
def test_a_malformed_body(
    web: TestClient, caplog: pytest.LogCaptureFixture, body: str | bytes
) -> None:
    caplog.set_level(logging.DEBUG)
    reply = web.post(PATH, content=body, headers={**RIGHT, "Content-Type": "application/json"})
    assert (reply.status_code, reply.json()["error"]["code"]) == (400, "bad_request")
    quiet(reply, caplog.text)


def test_it_is_refused_through_the_tunnel(web: TestClient, make_token: MakeToken) -> None:
    signed_in = {
        **RIGHT,
        "Cf-Ray": "0123456789abcdef-SJC",
        "Cf-Access-Jwt-Assertion": make_token(),
    }
    # The sign-in is good: it is this route that refuses.
    assert web.get("/api/profiles", headers=signed_in).status_code == 200
    reply = web.post(PATH, json={"email": EMAIL}, headers=signed_in)
    assert (reply.status_code, reply.json()["error"]["code"]) == (403, "forbidden")


def test_it_does_not_exist_without_a_secret(client: TestClient) -> None:
    reply = client.post(PATH, json={"email": EMAIL}, headers={"X-Fig-Mcp-Secret": SECRET})
    assert reply.status_code in (404, 405)


def test_the_secret_setting() -> None:
    assert Settings.from_env({}).mcp_secret is None
    assert Settings.from_env({"FIG_MCP_SECRET": ""}).mcp_secret is None
    set_up = Settings.from_env({"FIG_MCP_SECRET": "y" * 32})
    assert set_up.mcp_secret == "y" * 32
    assert "y" * 32 not in repr(set_up)


def test_a_short_secret_stops_the_server(settings: Settings) -> None:
    short = "z" * 31
    with pytest.raises(ValueError, match="FIG_MCP_SECRET") as from_env:
        Settings.from_env({"FIG_MCP_SECRET": short})
    with pytest.raises(ValueError, match="FIG_MCP_SECRET"):
        create_app(replace(settings, mcp_secret=short))
    assert short not in str(from_env.value)
