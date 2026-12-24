"""Starting the service, and who gets through the door."""

from __future__ import annotations

import logging
from typing import Any

import httpx2
import pytest

from fig_mcp import http, remote

INITIALIZE = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "test", "version": "1"}},
}
ACCEPT = {"accept": "application/json, text/event-stream"}


@pytest.fixture
def served(monkeypatch: pytest.MonkeyPatch) -> list[remote.HttpConfig]:
    """The settings that main would have served with."""
    configs: list[remote.HttpConfig] = []
    monkeypatch.setattr(remote, "serve_http", lambda server, config, **_: configs.append(config))
    monkeypatch.setattr(http.logsafe, "setup_logging", lambda *a, **k: None)  # keep pytest's own
    return configs


def test_starts_with_every_setting(env: dict[str, str], served: list[remote.HttpConfig]) -> None:
    assert http.main([], env) == 0
    [config] = served
    assert (config.bind, config.port, config.path) == ("127.0.0.1", 8081, "/mcp")
    assert config.access is not None
    assert not config.insecure_no_auth


@pytest.mark.parametrize("name", ["CF_ACCESS_TEAM_DOMAIN", "CF_ACCESS_AUD", "FIG_MCP_SECRET", "FIG_URL"])
@pytest.mark.parametrize("value", [None, "", "  "])
def test_does_not_start_without_a_setting(
    env: dict[str, str], served: list[remote.HttpConfig], capsys: Any, name: str, value: str | None
) -> None:
    if value is None:
        del env[name]
    else:
        env[name] = value
    assert http.main([], env) == 2
    assert not served
    assert name in capsys.readouterr().err


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CF_ACCESS_TEAM_DOMAIN", "https://"),
        ("CF_ACCESS_TEAM_DOMAIN", "example.com/path"),
        ("CF_ACCESS_AUD", ","),
        ("FIG_MCP_SECRET", "hunter2"),
        ("FIG_URL", "http://hunter2@fig"),
        ("MCP_HTTP_PORT", "eighty"),
    ],
)
def test_does_not_start_with_a_wrong_setting(
    env: dict[str, str], served: list[remote.HttpConfig], capsys: Any, name: str, value: str
) -> None:
    assert http.main([], env | {name: value}) == 2
    assert not served
    error = capsys.readouterr().err
    assert name in error
    assert "hunter2" not in error


def test_running_without_sign_in_is_not_offered(
    env: dict[str, str], served: list[remote.HttpConfig], capsys: Any
) -> None:
    for access in (env, {k: v for k, v in env.items() if not k.startswith("CF_")}):
        assert http.main(["--insecure-no-auth"], access) == 2
    assert not served
    assert "no arguments" in capsys.readouterr().err


@pytest.mark.anyio
async def test_a_request_without_a_sign_in_is_refused(fig: Any, running: Any) -> None:
    async with running() as service, httpx2.AsyncClient() as client:
        for headers in ({}, {remote.ACCESS_HEADER: "nonsense"}):
            answer = await client.post(f"{service.url}/mcp", json=INITIALIZE, headers=ACCEPT | headers)
            assert answer.status_code == 403
    assert fig.requests == []


@pytest.mark.anyio
async def test_a_service_token_is_refused_at_the_door(fig: Any, running: Any, sign_in: Any) -> None:
    async with running() as service, httpx2.AsyncClient() as client:
        headers = {remote.ACCESS_HEADER: sign_in(None, common_name="robot.access")}
        answer = await client.post(f"{service.url}/mcp", json=INITIALIZE, headers=ACCEPT | headers)
    assert answer.status_code == 403
    assert fig.requests == []


@pytest.mark.anyio
async def test_health_needs_no_sign_in_and_follows_fig(fig: Any, running: Any, monkeypatch: Any) -> None:
    monkeypatch.setattr(remote, "HEALTH_CHECK_INTERVAL", 0)
    async with running() as service, httpx2.AsyncClient() as client:
        for path in ("/healthz", "/mcp/healthz"):
            assert (await client.get(service.url + path)).json()["status"] == "ok"
        fig.answers["/api/health"] = (503, {"database": "error"})
        answer = await client.get(f"{service.url}/healthz")
    assert answer.status_code == 503
    assert fig.url not in answer.text


@pytest.mark.anyio
async def test_no_log_line_holds_an_email_or_the_secret(
    fig: Any, env: dict[str, str], running: Any, sign_in: Any, caplog: Any
) -> None:
    emails = ("alex@example.com", "jordan@example.com")
    with caplog.at_level(logging.DEBUG):
        async with running() as service:
            for email in emails:
                async with service.client(sign_in(email)) as client:
                    await client.call_tool("list_playlists", {})
                    fig.secret = "another" * 8
                    await client.call_tool("list_playlists", {})
                    fig.secret = env["FIG_MCP_SECRET"]
    assert "fig refused FIG_MCP_SECRET" in caplog.text
    for private in (*emails, env["FIG_MCP_SECRET"]):
        assert private not in caplog.text
