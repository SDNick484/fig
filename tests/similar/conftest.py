"""Fixtures for the tests of similar songs."""

from collections.abc import Iterator

import pytest

from fig.db import Database
from tests.providers.fake import Recorded
from tests.similar.helpers import World


@pytest.fixture
def world(db: Database) -> World:
    return World(db)


@pytest.fixture
def recorded() -> Iterator[Recorded]:
    """As in tests/providers."""
    fake = Recorded()
    yield fake
    assert fake.unexpected == []
