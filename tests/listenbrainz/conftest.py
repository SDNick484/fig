"""Profiles, plays, and an app and a job that talk to a fake ListenBrainz."""

import itertools
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.jobs.worker import JobContext, RetryLater
from fig.listenbrainz.job import send_plays
from tests.factories import make_profile, make_track
from tests.listenbrainz.fake import FakeListenBrainz

NOW = 1_800_000_000


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def refuse(*_: object, **__: object) -> None:
        pytest.fail("a test asked for the address of a real host")

    monkeypatch.setattr("socket.getaddrinfo", refuse)


@pytest.fixture
def fake() -> FakeListenBrainz:
    return FakeListenBrainz()


@pytest.fixture
def settings(settings: Settings) -> Settings:
    return replace(settings, providers_enabled=True)


@pytest.fixture
def app(settings: Settings, fake: FakeListenBrainz) -> FastAPI:
    app = create_app(settings)
    app.state.listenbrainz = fake.client()
    return app


@pytest.fixture
def store(app: FastAPI) -> Database:
    database: Database = app.state.db
    return database


class Clock:
    """The time of day, for the app and for the job."""

    def __init__(self) -> None:
        self.time = float(NOW)

    def __call__(self) -> float:
        return self.time


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    clock = Clock()
    # Not time.time itself, which everything in the process shares.
    monkeypatch.setattr("fig.api.listenbrainz.time", SimpleNamespace(time=clock))
    return clock


class Listener:
    """A profile, what it plays, and what it asks of the API."""

    def __init__(self, client: TestClient, db: Database, name: str) -> None:
        self._client = client
        self._db = db
        self._numbers = itertools.count(1)
        with db.write() as conn:
            self.id = make_profile(conn, name)
        self.headers = {"X-Fig-Profile": str(self.id)}

    def play(self, title: str = "", at: float = NOW, **track: object) -> str:
        """Put a play in the database, and return its title. `started_at` and `kind` are its own."""
        number = next(self._numbers)
        title = title or f"Song {self.id}-{number}"
        started_at, kind = track.pop("started_at", None), track.pop("kind", "play")
        with self._db.write() as conn:
            columns = {"title": title, "artist": "Artist", "length_ms": 200_000, **track}
            conn.execute(
                "INSERT INTO plays (profile_id, event_id, track_id, kind, fraction, at, started_at)"
                " VALUES (?, ?, ?, ?, 1, ?, ?)",
                (self.id, f"e{number}", make_track(conn, **columns), kind, int(at), started_at),
            )
        return title

    def account(self) -> dict[str, object]:
        response = self._client.get("/api/listenbrainz", headers=self.headers)
        assert response.status_code == 200, response.text
        answer: dict[str, object] = response.json()
        return answer

    def connect(self, token: str) -> dict[str, object]:
        response = self._client.put(
            "/api/listenbrainz", json={"token": token}, headers=self.headers
        )
        assert response.status_code == 200, response.text
        answer: dict[str, object] = response.json()
        return answer

    def past(self) -> dict[str, object]:
        answer: dict[str, object] = self._client.post(
            "/api/listenbrainz/past", headers=self.headers
        ).json()
        return answer

    def disconnect(self) -> dict[str, object]:
        answer: dict[str, object] = self._client.delete(
            "/api/listenbrainz", headers=self.headers
        ).json()
        return answer


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as test_client:
        yield test_client


@pytest.fixture
def alex(client: TestClient, store: Database, clock: Clock) -> Listener:
    return Listener(client, store, "Alex")


@pytest.fixture
def sam(client: TestClient, store: Database, clock: Clock) -> Listener:
    return Listener(client, store, "Sam")


Send = Callable[[Listener], float | None]


@pytest.fixture
def send(store: Database, settings: Settings, fake: FakeListenBrainz, clock: Clock) -> Send:
    """Run the job of a listener. The seconds until it wants to run again, or None."""

    def run(listener: Listener) -> float | None:
        context = JobContext(store, settings)
        try:
            send_plays(context, listener.id, fake.client(), now=clock, clock=time.monotonic)
        except RetryLater as later:
            return later.seconds
        return None

    return run
