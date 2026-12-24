import logging
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.jobs.queue import JobQueue
from fig.listenbrainz import accounts
from fig.listenbrainz.job import KIND
from tests.listenbrainz.conftest import NOW, Clock, Listener, Send
from tests.listenbrainz.fake import TOKEN_A, TOKEN_B, FakeListenBrainz

NOTHING = {
    "status": "none",
    "userName": None,
    "waiting": 0,
    "pastPlays": 0,
    "lastSentAt": None,
    "problem": None,
}


def jobs(db: Database) -> list[tuple[str, int]]:
    """The keys of the jobs that send, and whether each may run now."""
    with db.read() as conn:
        rows = conn.execute("SELECT key, run_at = 0 FROM jobs WHERE kind = ? ORDER BY id", (KIND,))
        return [tuple(row) for row in rows]


def test_connecting(alex: Listener, sam: Listener, store: Database) -> None:
    alex.play()
    alex.play()
    assert alex.account() == NOTHING
    connected = {**NOTHING, "status": "on", "userName": "alex_lb", "pastPlays": 2}
    assert alex.connect(f"  {TOKEN_A}\n") == connected
    assert alex.account() == connected
    assert sam.account() == NOTHING
    assert jobs(store) == [(str(alex.id), 1)]


def test_a_bad_token_leaves_the_earlier_account(
    alex: Listener, client: TestClient, fake: FakeListenBrainz
) -> None:
    before = alex.connect(TOKEN_A)
    for token in ("unknown", "", "two words"):
        response = client.put("/api/listenbrainz", json={"token": token}, headers=alex.headers)
        assert (response.status_code, response.json()["error"]["code"]) == (400, "bad_token")
    fake.script = [500, httpx.ConnectTimeout("slow"), 429]
    for _ in range(3):
        response = client.put("/api/listenbrainz", json={"token": TOKEN_B}, headers=alex.headers)
        assert (response.status_code, response.json()["error"]["code"]) == (503, "unavailable")
    assert alex.account() == before


@pytest.mark.parametrize(
    "body",
    [
        b"",
        f'{{"token": "{TOKEN_A}"'.encode(),
        f'"{TOKEN_A}"'.encode(),
        f'["{TOKEN_A}"]'.encode(),
        f'{{"{TOKEN_A}": 1}}'.encode(),
        f'{{"token": ["{TOKEN_A}"]}}'.encode(),
        f'{{"token": "{TOKEN_A * 300}"}}'.encode(),
        b"[" * 4000,
        b"\xff",
    ],
)
def test_a_body_that_is_not_right_is_not_repeated(
    alex: Listener, client: TestClient, body: bytes, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    response = client.put("/api/listenbrainz", content=body, headers=alex.headers)
    assert response.status_code == 400
    assert TOKEN_A not in response.text + str(response.headers) + caplog.text
    assert alex.account() == NOTHING


def test_every_route_needs_a_profile(client: TestClient) -> None:
    for method, path in (("GET", ""), ("PUT", ""), ("DELETE", ""), ("POST", "/past")):
        response = client.request(method, "/api/listenbrainz" + path, json={"token": TOKEN_A})
        assert (response.status_code, response.json()["error"]["code"]) == (400, "bad_profile")


def test_a_play_starts_the_job_only_for_a_listener_who_connected(
    alex: Listener, sam: Listener, client: TestClient, store: Database
) -> None:
    with store.write() as conn:
        track = conn.execute(
            "INSERT INTO tracks (path, size, mtime_ns, added_at, title, artist)"
            " VALUES ('a.flac', 1, 1, 1, 'T', 'A') RETURNING id"
        ).fetchone()["id"]
    alex.connect(TOKEN_A)
    with store.write() as conn:
        conn.execute("DELETE FROM jobs")

    def post(listener: Listener, ident: str, kind: str) -> None:
        event = {"id": ident, "trackId": track, "kind": kind, "fraction": 1, "at": 1}
        response = client.post("/api/events", json={"events": [event]}, headers=listener.headers)
        assert response.json() == {"accepted": [ident]}

    post(sam, "a", "play")
    post(alex, "b", "skip")
    assert jobs(store) == []
    post(alex, "c", "play")
    assert jobs(store) == [(str(alex.id), 1)]


def test_past_plays_are_asked_for(alex: Listener) -> None:
    assert alex.past() == NOTHING  # without an account it does nothing
    alex.play(at=NOW - 100)
    assert alex.connect(TOKEN_A)["pastPlays"] == 1
    answer = alex.past()
    assert (answer["waiting"], answer["pastPlays"]) == (1, 0)


def test_what_cannot_be_sent_is_not_counted(alex: Listener) -> None:
    alex.play(title=" ")
    alex.play(artist="")
    alex.play(kind="skip")
    alex.play(started_at=1033430399)
    alex.play(started_at=1033430400)
    assert alex.connect(TOKEN_A)["pastPlays"] == 1
    assert alex.past()["waiting"] == 1


def test_disconnecting_forgets_the_token(alex: Listener, store: Database) -> None:
    alex.connect(TOKEN_A)
    assert alex.disconnect() == NOTHING
    with store.read() as conn:
        assert conn.execute("SELECT * FROM listenbrainz_accounts").fetchall() == []


def test_deleting_a_profile_deletes_its_account(
    alex: Listener, sam: Listener, client: TestClient, store: Database, send: Send
) -> None:
    alex.connect(TOKEN_A)
    alex.play(at=NOW + 5)
    send(alex)
    sam.connect(TOKEN_B)
    path = f"/api/profiles/{alex.id}?confirm=Alex"
    assert client.delete(path).status_code == 204
    with store.read() as conn:
        assert accounts.connected_profiles(conn) == [sam.id]
        assert conn.execute("SELECT count(*) FROM listenbrainz_sent").fetchone()[0] == 0
    assert send(alex) is None


def test_providers_off(
    alex: Listener, store: Database, settings: Settings, fake: FakeListenBrainz
) -> None:
    alex.connect(TOKEN_A)
    alex.play(at=NOW + 5)
    with store.write() as conn:
        conn.execute("DELETE FROM jobs")
    asked = len(fake.requests)
    app = create_app(replace(settings, providers_enabled=False))
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest", **alex.headers}) as client:
        account = client.get("/api/listenbrainz").json()
        assert (account["status"], account["userName"], account["waiting"]) == (
            "disabled",
            "alex_lb",
            1,
        )
        assert account["problem"]
        response = client.put("/api/listenbrainz", json={"token": TOKEN_B})
        assert (response.status_code, response.json()["error"]["code"]) == (503, "unavailable")
        assert client.post("/api/listenbrainz/past").json()["status"] == "disabled"
    assert jobs(store) == []
    assert len(fake.requests) == asked

    create_app(settings)  # they are turned on again
    assert jobs(store) == [(str(alex.id), 1)]


def test_a_new_token_ends_the_queues_delay(alex: Listener, app: FastAPI, clock: Clock) -> None:
    queue: JobQueue = app.state.jobs
    alex.connect(TOKEN_A)
    job = queue.claim()
    assert job is not None
    queue.postpone(job, 86400)
    alex.connect(TOKEN_A)
    assert queue.claim() is not None


def test_the_token_is_nowhere_in_what_an_account_shows(
    alex: Listener,
    store: Database,
    fake: FakeListenBrainz,
    send: Send,
    caplog: pytest.LogCaptureFixture,
    capfd: pytest.CaptureFixture[str],
    client: TestClient,
) -> None:
    caplog.set_level(logging.DEBUG)
    shown = [alex.connect(TOKEN_A), alex.account(), alex.past()]
    alex.play(at=NOW + 5)
    fake.script = [httpx.ReadError(TOKEN_A)]
    assert send(alex) == 60
    shown.append(alex.account())
    with store.read() as conn:
        shown.append({"account": repr(accounts.load(conn, alex.id))})
    del fake.accounts[TOKEN_A]
    with store.write() as conn:
        conn.execute("UPDATE listenbrainz_accounts SET retry_at = 0")
    send(alex)
    shown.append(alex.account())
    assert shown[-1]["status"] == "refused"
    shown += [client.get("/api/profiles").json(), alex.disconnect()]
    captured = capfd.readouterr()
    assert TOKEN_A not in str(shown) + caplog.text + captured.out + captured.err
