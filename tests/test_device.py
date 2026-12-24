"""GET and PUT /api/device/state."""

import asyncio
import json
import re
import time
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from starlette.types import Message

from fig.db import Database
from tests.factories import make_profile

URL = "/api/device/state"
YEAR = 365 * 24 * 60 * 60
CHANGE = {"X-Requested-With": "XMLHttpRequest"}


@pytest.fixture
def database(client: TestClient) -> Database:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    return db


@pytest.fixture
def alex(database: Database) -> dict[str, str]:
    with database.write() as conn:
        return {"X-Fig-Profile": str(make_profile(conn, "Alex"))}


@pytest.fixture
def sam(database: Database) -> dict[str, str]:
    with database.write() as conn:
        return {"X-Fig-Profile": str(make_profile(conn, "Sam"))}


def rows(database: Database) -> list[str]:
    with database.read() as conn:
        return [r["device_id"] for r in conn.execute("SELECT device_id FROM device_state")]


def test_nothing_stored_is_null(client: TestClient, alex: dict[str, str]) -> None:
    reply = client.get(URL, headers=alex)
    assert reply.status_code == 200
    assert reply.json() is None
    assert reply.headers["cache-control"] == "no-store"


@pytest.mark.parametrize("method", ["GET", "PUT"])
def test_the_first_call_sets_the_cookie(
    client: TestClient, alex: dict[str, str], method: str
) -> None:
    reply = client.request(method, URL, headers=alex, content=b"{}" if method == "PUT" else None)
    assert reply.status_code in (200, 204)
    cookie = reply.headers["set-cookie"]
    assert re.match(r"fig_device=[0-9a-f]{32};", cookie)
    attributes = {part.strip().lower() for part in cookie.split(";")[1:]}
    assert {"httponly", "samesite=lax", f"max-age={400 * 86400}", "path=/"} <= attributes
    # Plain http at home, where a Secure cookie would never come back.
    assert "secure" not in attributes


def test_the_cookie_is_kept(client: TestClient, alex: dict[str, str]) -> None:
    client.get(URL, headers=alex)
    first = client.cookies["fig_device"]
    client.put(URL, json={"position": 1}, headers=alex)
    reply = client.get(URL, headers=alex)
    assert client.cookies["fig_device"] == first
    # Sent again, so that a device in use does not lose it after 400 days.
    assert f"fig_device={first};" in reply.headers["set-cookie"]


@pytest.mark.parametrize(
    "value", ["x", "A" * 32, "a" * 31, "a" * 33, "a" * 31 + "g", "../../etc", ""]
)
def test_a_cookie_the_server_did_not_make_is_replaced(
    client: TestClient, database: Database, alex: dict[str, str], value: str
) -> None:
    reply = client.put(URL, json=1, headers={**alex, "Cookie": f"fig_device={value}"})
    assert reply.status_code == 204
    (stored,) = rows(database)
    assert stored != value
    assert re.fullmatch(r"[0-9a-f]{32}", stored)
    assert f"fig_device={stored};" in reply.headers["set-cookie"]


@pytest.mark.parametrize(
    "state",
    [{"queue": [1, 1, 2], "name": "Mix"}, [], 0, "text", False],
)
def test_state_round_trips(client: TestClient, alex: dict[str, str], state: object) -> None:
    assert client.put(URL, json=state, headers=alex).status_code == 204
    reply = client.get(URL, headers=alex)
    assert reply.json() == state
    assert reply.headers["content-type"] == "application/json"


def test_state_is_per_device_and_profile(
    client: TestClient, alex: dict[str, str], sam: dict[str, str]
) -> None:
    client.put(URL, json={"who": "alex"}, headers=alex)
    client.put(URL, json={"who": "sam"}, headers=sam)
    assert client.get(URL, headers=alex).json() == {"who": "alex"}
    assert client.get(URL, headers=sam).json() == {"who": "sam"}

    client.put(URL, json={"who": "alex again"}, headers=alex)
    assert client.get(URL, headers=alex).json() == {"who": "alex again"}

    client.cookies.clear()
    assert client.get(URL, headers=alex).json() is None


def test_a_profile_is_required(client: TestClient) -> None:
    assert client.get(URL).status_code == 400
    assert client.put(URL, json={}).status_code == 400


def body_of(size: int) -> bytes:
    return b'"' + b"x" * (size - 2) + b'"'


def test_a_body_of_1_mb_is_taken(client: TestClient, alex: dict[str, str]) -> None:
    assert client.put(URL, content=body_of(1024 * 1024), headers=alex).status_code == 204


def chunks() -> Iterator[bytes]:
    """A body with no Content-Length."""
    for _ in range(17):
        yield b"x" * 65536


@pytest.mark.parametrize("content", ["declared", "chunked"])
def test_a_body_over_1_mb_is_refused_before_parsing(
    client: TestClient,
    database: Database,
    alex: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    content: str,
) -> None:
    def parse(*args: object, **kwargs: object) -> None:
        raise AssertionError("parsed")

    body = body_of(1024 * 1024 + 1) if content == "declared" else chunks()
    monkeypatch.setattr("fig.api.device.parse_state", parse)
    reply = client.put(URL, content=body, headers=alex)
    assert reply.status_code == 413
    assert reply.json()["error"]["code"] == "too_large"
    assert rows(database) == []


@pytest.mark.parametrize(
    "body",
    [b"", b"{", b"NaN", b"[Infinity]", b"\xff", b"\xef\xbb\xbf{}", b"[" * 100_000],
    ids=["empty", "cut-off", "nan", "infinity", "not-utf-8", "bom", "too-deep"],
)
def test_a_body_that_is_not_json_is_refused(
    client: TestClient, database: Database, alex: dict[str, str], body: bytes
) -> None:
    reply = client.put(URL, content=body, headers=alex)
    assert reply.status_code == 400
    assert rows(database) == []


def test_deeply_nested_state_is_opaque(client: TestClient, alex: dict[str, str]) -> None:
    body = b"[" * 1500 + b"]" * 1500
    assert client.put(URL, content=body, headers=alex).status_code == 204
    assert client.get(URL, headers=alex).content == body


def test_a_page_that_goes_away_while_it_saves_is_no_server_error(
    client: TestClient, database: Database, alex: dict[str, str]
) -> None:
    messages = iter(
        [
            {"type": "http.request", "body": b'{"rows":', "more_body": True},
            {"type": "http.disconnect"},
        ]
    )

    async def receive() -> Message:
        return next(messages)

    async def send(message: Message) -> None:
        pass

    headers = {"Host": "testserver", **CHANGE, **alex}
    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "PUT",
        "scheme": "http",
        "path": URL,
        "raw_path": URL.encode(),
        "query_string": b"",
        "root_path": "",
        "headers": [(k.lower().encode(), v.encode()) for k, v in headers.items()],
        "client": ("127.0.0.1", 1),
        "server": ("testserver", 80),
    }
    asyncio.run(client.app(scope, receive, send))  # raises what the server would log
    assert rows(database) == []


def test_state_unused_for_a_year_is_removed_on_write(
    client: TestClient, database: Database, alex: dict[str, str]
) -> None:
    now = int(time.time())
    profile = alex["X-Fig-Profile"]
    with database.write() as conn:
        for device, age in [("old", YEAR + 60), ("recent", YEAR - 60)]:
            conn.execute(
                "INSERT INTO device_state (device_id, profile_id, state, updated_at)"
                " VALUES (?, ?, '1', ?)",
                (device, profile, now - age),
            )
    client.get(URL, headers=alex)
    assert sorted(rows(database)) == ["old", "recent"]
    client.put(URL, json=2, headers=alex)
    assert "old" not in rows(database)
    assert "recent" in rows(database)


def test_saving_again_counts_as_use(
    client: TestClient, database: Database, alex: dict[str, str]
) -> None:
    client.put(URL, json=1, headers=alex)
    with database.write() as conn:
        conn.execute("UPDATE device_state SET updated_at = 0")
    client.put(URL, content=json.dumps(2), headers=alex)
    assert client.get(URL, headers=alex).json() == 2
    with database.read() as conn:
        assert conn.execute("SELECT updated_at FROM device_state").fetchone()[0] > 0


def test_deleting_a_profile_removes_its_state(
    client: TestClient, database: Database, alex: dict[str, str]
) -> None:
    client.put(URL, json=1, headers=alex)
    with database.write() as conn:
        conn.execute("DELETE FROM profiles WHERE id = ?", (alex["X-Fig-Profile"],))
    assert rows(database) == []
