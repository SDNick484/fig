"""Fixtures for the tests of similar songs."""

import pytest

from fig.db import Database
from tests.similar.helpers import World


@pytest.fixture
def world(db: Database) -> World:
    return World(db)
