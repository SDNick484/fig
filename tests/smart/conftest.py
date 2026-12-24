"""Fixtures for the smart playlist tests."""

import pytest

from fig.db import Database
from tests.smart.helpers import Library


@pytest.fixture
def lib(db: Database) -> Library:
    return Library(db)
