"""Fixtures for scans. See songs.py for the library they read."""

from pathlib import Path

import pytest

from fig.config import Settings
from fig.db import Database
from fig.jobs.worker import JobContext
from fig.library import scanner
from tests.library.songs import Reads


@pytest.fixture
def ctx(db: Database, settings: Settings) -> JobContext:
    return JobContext(db, settings)


@pytest.fixture
def music(settings: Settings) -> Path:
    return settings.music_dir


@pytest.fixture
def reads(music: Path, monkeypatch: pytest.MonkeyPatch) -> Reads:
    fake = Reads(music)
    monkeypatch.setattr(scanner, "read_tags", fake)
    return fake
