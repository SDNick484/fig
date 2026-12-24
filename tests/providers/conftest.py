from collections.abc import Iterator

import pytest

from tests.providers.fake import Recorded


@pytest.fixture
def recorded() -> Iterator[Recorded]:
    fake = Recorded()
    yield fake
    assert fake.unexpected == []
