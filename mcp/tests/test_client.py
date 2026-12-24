from __future__ import annotations

import logging
from typing import Any

import pytest

from fig_mcp.client import MAX_BODY, NOT_ANSWERING, FigClient, FigError, check_secret, check_url

SECRET = "0123456789abcdef" * 4


@pytest.fixture
def client(fig: Any) -> FigClient:
    return FigClient(fig.url, SECRET)


def test_the_secret_goes_only_to_the_profile_route(fig: Any, client: FigClient) -> None:
    assert client.profile_id("alex@example.com") == 1
    client.get(1, "/api/playlists")
    client.post(1, "/api/search", {"filter": "", "limit": 1, "offset": 0})
    client.healthy()
    with_secret = [path for _, path, headers, _ in fig.requests if SECRET in headers.values()]
    assert with_secret == ["/api/mcp/profile"]


def test_an_unknown_email_is_no_profile(client: FigClient) -> None:
    assert client.profile_id("jordan@example.com") is None


def test_a_refused_secret_is_said_without_showing_it(fig: Any, client: FigClient, caplog: Any) -> None:
    fig.secret = "another" * 8
    with pytest.raises(FigError) as refused:
        client.profile_id("alex@example.com")
    assert "does not accept" in refused.value.message
    assert "FIG_MCP_SECRET" in caplog.text
    assert SECRET not in caplog.text + refused.value.message


def test_a_host_name_that_fig_does_not_allow_is_explained(fig: Any, client: FigClient, caplog: Any) -> None:
    fig.answers["/api/mcp/profile"] = (400, {"error": {"code": "bad_request", "message": "Not allowed"}})
    with pytest.raises(FigError, match="FIG_ALLOWED_HOSTS") as refused:
        client.profile_id("alex@example.com")
    assert "FIG_ALLOWED_HOSTS" in caplog.text
    assert "127.0.0.1" not in caplog.text + refused.value.message


@pytest.mark.parametrize("answer", [{}, [], {"profileId": None}, {"profileId": True}, {"profileId": "1"}])
def test_a_profile_answer_that_is_not_an_id_is_an_error(fig: Any, client: FigClient, answer: Any) -> None:
    fig.answers["/api/mcp/profile"] = (200, answer)
    with pytest.raises(FigError):
        client.profile_id("alex@example.com")


def test_fig_is_not_there(caplog: Any) -> None:
    client = FigClient("http://127.0.0.1:9", SECRET)  # the discard port, where nothing listens
    with caplog.at_level(logging.DEBUG), pytest.raises(FigError) as failed:
        client.profile_id("alex@example.com")
    assert failed.value.message == NOT_ANSWERING
    assert failed.value.status is None
    assert not client.healthy()
    assert "127.0.0.1" not in caplog.text + failed.value.message
    assert "alex" not in caplog.text


def test_fig_stalls_or_hangs_up(fig: Any) -> None:
    fig.drop = {"/api/playlists"}
    client = FigClient(fig.url, SECRET)
    with pytest.raises(FigError, match="not answering"):
        client.post(1, "/api/playlists", {"name": "x", "trackIds": []})
    assert len(fig.requests) == 1  # never repeated


@pytest.mark.parametrize(
    ("status", "body", "message"),
    [
        (400, {"error": {"code": "bad", "message": "Too long"}}, "Too long"),
        (400, {"error": {"code": "bad_rule", "message": "No such field"}, "term": 1}, "Rule 2: No such field"),
        (400, b"<html>", "fig could not answer that. Its log may say why."),
        (404, [], "fig could not answer that. Its log may say why."),
        (500, {"error": {"code": "internal", "message": "inside"}}, "fig could not answer that. Its log may say why."),
        (302, b"", "fig could not answer that. Its log may say why."),
        (200, b"not json", "fig sent an answer that this service does not understand."),
        (200, b" " * (MAX_BODY + 1), "fig sent more than this service accepts."),
    ],
)
def test_other_answers(fig: Any, client: FigClient, status: int, body: Any, message: str) -> None:
    fig.answers["/api/playlists"] = (status, body)
    with pytest.raises(FigError) as failed:
        client.get(1, "/api/playlists")
    assert failed.value.message == message
    assert len(fig.requests) == 1  # a redirect is not followed


def test_no_proxy_is_used(fig: Any, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")
    assert FigClient(fig.url, SECRET).healthy()


def test_unhealthy(fig: Any, client: FigClient) -> None:
    assert client.healthy()
    fig.answers["/api/health"] = (503, {"database": "error"})
    assert not client.healthy()


@pytest.mark.parametrize("url", ["http://fig:8080", "http://fig:8080/", "https://fig.example.com"])
def test_addresses(url: str) -> None:
    assert check_url(url) == url.rstrip("/")


@pytest.mark.parametrize(
    "url",
    [
        "fig:8080",
        "file:///etc/passwd",
        "http://",
        "http://user:hunter2@fig",
        "http://fig/api",
        "http://fig?hunter2",
        "http://fig#hunter2",
        "http://fig:hunter2",
        "http://[hunter2",
        "http://fig\nhunter2",
    ],
)
def test_bad_addresses_are_not_repeated(url: str) -> None:
    with pytest.raises(ValueError, match="FIG_URL") as refused:
        check_url(url)
    assert "hunter2" not in str(refused.value)


@pytest.mark.parametrize("secret", ["", "k" * 31, "k" * 32 + "\n", "k" * 20 + " " + "k" * 20, "é" * 40])
def test_bad_secrets_are_not_repeated(secret: str) -> None:
    with pytest.raises(ValueError, match="FIG_MCP_SECRET") as refused:
        check_secret(secret)
    assert not secret or secret not in str(refused.value)
