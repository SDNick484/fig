import asyncio
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.lyrics import service
from fig.providers.base import (
    Found,
    LyricsPayload,
    NotFound,
    Result,
    TrackQuery,
    TryLater,
)
from fig.providers.http import ProviderHttp
from fig.providers.service import ProviderService, Shared
from tests.factories import make_track

NOTHING = {"instrumental": False, "plain": "", "lines": None, "source": ""}


class Fake:
    name = "lrclib"
    kind = "lyrics"
    min_interval = 0.0

    def __init__(self) -> None:
        self.answer: Result[LyricsPayload] = NotFound()
        self.asked: list[TrackQuery] = []

    def cache_key(self, q: TrackQuery) -> str:
        return str(len(self.asked))  # never answered from the cache

    def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result[Any]:
        self.asked.append(q)
        return self.answer


@pytest.fixture
def provider() -> Fake:
    return Fake()


@pytest.fixture
def lyrics_client(settings: Settings, library_copy: Path, provider: Fake) -> Iterator[TestClient]:
    settings = replace(settings, music_dir=library_copy, providers_enabled=True)
    app = create_app(settings)
    app.state.providers = ProviderService(
        app.state.db, settings, providers=[provider], shared=Shared()
    )
    with TestClient(app) as client:
        yield client


def add(client: TestClient, path: str) -> int:
    db: Database = client.app.state.db  # type: ignore[attr-defined]
    with db.write() as conn:
        return make_track(conn, path=path, title="Dusk", artist="Alex Band")


def get(client: TestClient, track_id: int, **headers: str) -> dict[str, Any]:
    response = client.get(f"/api/lyrics/{track_id}", headers=headers)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def test_synced_lrc_file(lyrics_client: TestClient, provider: Fake) -> None:
    track = add(lyrics_client, "Alex Band/First Light/03 Dusk.ogg")
    assert get(lyrics_client, track) == {
        "status": "found",
        "instrumental": False,
        "plain": "First line\nSecond line",
        "lines": [{"ms": 0, "text": "First line"}, {"ms": 500, "text": "Second line"}],
        "source": "lrc file",
    }
    assert provider.asked == []


def test_embedded_tag_and_a_profile_header(lyrics_client: TestClient) -> None:
    track = add(lyrics_client, "Alex Band/First Light/01 Morning.mp3")
    body = get(lyrics_client, track, **{"X-Fig-Profile": "999"})
    assert (body["status"], body["source"], body["lines"]) == ("found", "tag", None)
    assert body["plain"] == "First line\nSecond line"


def test_a_new_file_shows_at_once(lyrics_client: TestClient, library_copy: Path) -> None:
    track = add(lyrics_client, "Loose/untagged.mp3")
    assert get(lyrics_client, track)["status"] == "none"
    (library_copy / "Loose/untagged.lrc").write_text("[00:01.00]new")
    assert get(lyrics_client, track)["plain"] == "new"


@pytest.mark.parametrize("track_id", ["999", "abc", "9" * 40])
def test_unknown_track(lyrics_client: TestClient, track_id: str) -> None:
    response = lyrics_client.get(f"/api/lyrics/{track_id}")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("answer", "status"), [(NotFound(), "none"), (TryLater(30), "later")], ids=["none", "later"]
)
def test_nothing_found(
    lyrics_client: TestClient, provider: Fake, answer: Result[LyricsPayload], status: str
) -> None:
    provider.answer = answer
    track = add(lyrics_client, "Loose/untagged.mp3")
    assert get(lyrics_client, track) == {"status": status, **NOTHING}


def test_the_provider_is_asked_for_a_missing_file(
    lyrics_client: TestClient, provider: Fake
) -> None:
    provider.answer = Found(LyricsPayload("words\r\nmore\n", None, False, "lrclib"))
    track = add(lyrics_client, "gone/away.mp3")
    assert get(lyrics_client, track) == {
        "status": "found",
        **NOTHING,
        "plain": "words\nmore",
        "source": "lrclib",
    }
    assert [q.title for q in provider.asked] == ["Dusk"]


def test_provider_synced(lyrics_client: TestClient, provider: Fake) -> None:
    provider.answer = Found(LyricsPayload("other", "[00:01.00]one", False, "lrclib"))
    body = get(lyrics_client, add(lyrics_client, "gone/away.mp3"))
    assert (body["plain"], body["lines"]) == ("one", [{"ms": 1000, "text": "one"}])


@pytest.mark.parametrize(
    ("plain", "expected"), [("plain words", "plain words"), ("", "one\ntwo")], ids=["plain", "lrc"]
)
def test_an_unusable_provider_lrc(
    lyrics_client: TestClient, provider: Fake, plain: str, expected: str
) -> None:
    provider.answer = Found(LyricsPayload(plain, "[00:01.00]one\ntwo", False, "lrclib"))
    body = get(lyrics_client, add(lyrics_client, "gone/away.mp3"))
    assert (body["status"], body["plain"], body["lines"]) == ("found", expected, None)


def test_instrumental(lyrics_client: TestClient, provider: Fake) -> None:
    provider.answer = Found(LyricsPayload("", None, True, "lrclib"))
    assert get(lyrics_client, add(lyrics_client, "gone/away.mp3")) == {
        "status": "found",
        **NOTHING,
        "instrumental": True,
        "source": "lrclib",
    }


def test_an_empty_provider_answer(lyrics_client: TestClient, provider: Fake) -> None:
    provider.answer = Found(LyricsPayload("", None, False, "lrclib"))
    assert get(lyrics_client, add(lyrics_client, "gone/away.mp3"))["status"] == "none"


def test_files_are_read_off_the_event_loop(
    lyrics_client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    on_loop: list[bool] = []
    find_local = service.find_local

    def checked(root: Path, path: str) -> object:
        try:
            asyncio.get_running_loop()
            on_loop.append(True)
        except RuntimeError:
            on_loop.append(False)
        return find_local(root, path)

    monkeypatch.setattr(service, "find_local", checked)
    get(lyrics_client, add(lyrics_client, "Loose/untagged.mp3"))
    assert on_loop == [False]
