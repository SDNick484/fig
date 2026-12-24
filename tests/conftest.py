"""Shared fixtures."""

import fcntl
import os
import shutil
from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database, migrate
from scripts.make_fixtures import make_fixtures
from tests.processes import Start, children


@pytest.fixture(scope="session")
def library(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """A folder of short audio files, made once per run. Do not change it: see library_copy."""
    root = tmp_path_factory.getbasetemp()
    if os.environ.get("PYTEST_XDIST_WORKER"):
        root = root.parent  # shared by all workers
    folder, done = root / "library", root / "library.done"
    with (root / "library.lock").open("w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if not done.exists():
            shutil.rmtree(folder, ignore_errors=True)
            make_fixtures(folder)
            done.touch()
    return folder


@pytest.fixture
def library_copy(library: Path, tmp_path: Path) -> Path:
    """A private copy of the library, for tests that change files."""
    return Path(shutil.copytree(library, tmp_path / "library"))


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    music = tmp_path / "music"
    music.mkdir()
    return Settings(
        music_dir=music,
        data_dir=tmp_path / "data",
        allowed_hosts=["testserver"],
        providers_enabled=False,
        web_dir=None,
        run_worker=False,  # tests/jobs turns it on
    )


@pytest.fixture
def db(settings: Settings) -> Database:
    database = Database(settings.data_dir / "fig.db")
    migrate(database)
    return database


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    return create_app(settings)


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    """A client that sends the header every change needs. Runs startup and shutdown."""
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as test_client:
        yield test_client


@pytest.fixture
def start() -> Iterator[Start]:
    """Starts Python code in other processes, and ends them with the test."""
    with children() as start:
        yield start
