"""A profile and three tracks, and helpers for the statistics endpoints."""

from collections.abc import Callable
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fig.db import Database
from tests.factories import make_profile, make_track


@pytest.fixture
def store(app: FastAPI) -> Database:
    database: Database = app.state.db
    return database


@pytest.fixture
def add_profile(store: Database) -> Callable[[str], int]:
    def add(name: str) -> int:
        with store.write() as conn:
            return make_profile(conn, name)

    return add


@pytest.fixture
def add_track(store: Database) -> Callable[..., int]:
    def add(**columns: object) -> int:
        with store.write() as conn:
            return make_track(conn, **columns)

    return add


@pytest.fixture
def alex(add_profile: Callable[[str], int]) -> dict[str, str]:
    """The headers of a request by a new profile."""
    return {"X-Fig-Profile": str(add_profile("Alex"))}


@pytest.fixture
def stats_of(client: TestClient) -> Callable[[dict[str, str], int], dict[str, Any]]:
    def read(headers: dict[str, str], track: int) -> dict[str, Any]:
        response = client.get(f"/api/tracks?ids={track}", headers=headers)
        stats: dict[str, Any] = response.json()["tracks"][0]["stats"]
        return stats

    return read
