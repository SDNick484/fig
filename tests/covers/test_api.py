from concurrent.futures import ThreadPoolExecutor
from io import BytesIO

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from fig.config import Settings
from fig.db import Database
from tests.covers.images import picture
from tests.factories import make_track


@pytest.fixture
def track(settings: Settings, db: Database) -> int:
    folder = settings.music_dir / "a"
    folder.mkdir()
    (folder / "1.flac").write_bytes(b"audio")
    (folder / "cover.png").write_bytes(picture(size=(1200, 1200)))
    with db.write() as conn:
        return make_track(conn, path="a/1.flac")


@pytest.mark.parametrize("size", [64, 300, 1000])
def test_a_cover_without_a_profile(client: TestClient, track: int, size: int) -> None:
    response = client.get(f"/api/covers/{track}?size={size}")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["cache-control"] == "private, max-age=86400"
    assert response.headers["etag"].endswith(f'-{size}"')
    assert Image.open(BytesIO(response.content)).size == (size, size)


def test_if_none_match_gets_304(client: TestClient, track: int) -> None:
    url = f"/api/covers/{track}?size=64"
    etag = client.get(url).headers["etag"]
    for value in (etag, f'"other", W/{etag}', "*"):
        response = client.get(url, headers={"If-None-Match": value})
        assert response.status_code == 304
        assert response.content == b""
        assert response.headers["etag"] == etag
    assert client.get(url, headers={"If-None-Match": '"other"'}).status_code == 200
    other_size = client.get(f"/api/covers/{track}?size=300", headers={"If-None-Match": etag})
    assert other_size.status_code == 200


@pytest.mark.parametrize("which", ["no cover", "no track"])
def test_404_is_not_cached(client: TestClient, settings: Settings, track: int, which: str) -> None:
    (settings.music_dir / "a/cover.png").unlink()
    response = client.get(f"/api/covers/{track if which == 'no cover' else 999}?size=64")
    assert response.status_code == 404
    assert response.headers["cache-control"] == "no-store"
    assert response.json()["error"]["code"] == "no_cover"


@pytest.mark.parametrize(
    "url",
    ["1?size=100", "1?size=064", "1?size=big", "1", "x?size=64", "0?size=64", f"{2**63}?size=64"],
)
def test_bad_requests(client: TestClient, url: str) -> None:
    assert client.get(f"/api/covers/{url}").status_code == 400


def test_the_same_new_cover_asked_for_at_once(client: TestClient, track: int) -> None:
    with ThreadPoolExecutor(max_workers=8) as pool:
        responses = list(pool.map(lambda _: client.get(f"/api/covers/{track}?size=64"), range(24)))
    assert {response.status_code for response in responses} == {200}
    assert len({response.content for response in responses}) == 1
