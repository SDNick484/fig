import pytest

from fig.config import Settings
from fig.covers.store import CoverStore


@pytest.fixture
def store(settings: Settings) -> CoverStore:
    return CoverStore(settings.data_dir / "covers", settings.music_dir)
