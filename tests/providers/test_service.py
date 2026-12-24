import json
import logging
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest
from fastapi import FastAPI

from fig.config import Settings
from fig.db import Database
from fig.providers.base import (
    CoverPayload,
    Found,
    LyricsPayload,
    NotFound,
    Result,
    TrackQuery,
    TryLater,
    WikiPayload,
    track_query,
)
from fig.providers.http import ProviderHttp
from fig.providers.service import ProviderService, Shared
from tests.factories import make_track
from tests.providers.fake import Recorded

QUERY = TrackQuery(track_id=1, title="Quiet Harbor", artist="The Examples")
LYRICS = LyricsPayload("words", None, False, "test")
DAY = 24 * 3600


class Fake:
    kind = "lyrics"
    min_interval = 0.0

    def __init__(self, name: str, *answers: object, kind: str = "lyrics") -> None:
        self.name = name
        self.kind = kind
        self.answers = list(answers)
        self.asked: list[TrackQuery] = []

    def cache_key(self, q: TrackQuery) -> str:
        return f"{q.artist}/{q.title}/{q.about}/{q.language}"

    def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result[Any]:
        self.asked.append(q)
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        if callable(answer):
            answer = answer(http)
        if isinstance(answer, BaseException):
            raise answer
        assert isinstance(answer, Found | NotFound | TryLater)
        return answer


class Make:
    def __init__(self, db: Database, settings: Settings, recorded: Recorded) -> None:
        self.db = db
        self.settings = replace(settings, providers_enabled=True)
        self.recorded = recorded
        self.shared = Shared()
        self.time = 1_000_000.0

    def __call__(self, *providers: Fake, enabled: bool = True) -> ProviderService:
        return ProviderService(
            self.db,
            replace(self.settings, providers_enabled=enabled),
            providers=providers,
            transport=self.recorded,
            resolve=self.recorded.resolve,
            shared=self.shared,
            now=lambda: self.time,
        )

    def rows(self) -> list[tuple[Any, ...]]:
        with self.db.read() as conn:
            return [tuple(row) for row in conn.execute("SELECT * FROM provider_cache")]


@pytest.fixture
def make(db: Database, settings: Settings, recorded: Recorded) -> Make:
    return Make(db, settings, recorded)


def test_found_is_cached_without_expiry(make: Make) -> None:
    provider = Fake("a", Found(LYRICS))
    assert make(provider).lookup("lyrics", QUERY) == Found(LYRICS)
    make.time += 3650 * DAY
    assert make(provider).lookup("lyrics", QUERY) == Found(LYRICS)
    assert len(provider.asked) == 1


def test_a_wiki_payload_comes_back_from_the_cache(make: Make) -> None:
    page = WikiPayload("T", "E", "https://example.com/T", None, "wikipedia")
    provider = Fake("w", Found(page), kind="wiki")
    query = replace(QUERY, about="album")
    make(provider).lookup("wiki", query)
    assert make(provider).lookup("wiki", query) == Found(page)
    make(provider).lookup("wiki", replace(QUERY, about="title"))
    assert [q.about for q in provider.asked] == ["album", "title"]


def test_the_language_setting_reaches_the_provider(make: Make) -> None:
    provider = Fake("a", NotFound())
    make.settings = replace(make.settings, wiki_language="de")
    make(provider).lookup("lyrics", QUERY)
    assert provider.asked[0].language == "de"


def test_not_found_is_cached_for_30_days(make: Make) -> None:
    provider = Fake("a", NotFound(), Found(LYRICS))
    assert make(provider).lookup("lyrics", QUERY) == NotFound()
    make.time += 30 * DAY - 1
    assert make(provider).lookup("lyrics", QUERY) == NotFound()
    assert len(provider.asked) == 1
    make.time += 1
    assert make(provider).lookup("lyrics", QUERY) == Found(LYRICS)


def test_try_later_is_never_cached(make: Make) -> None:
    provider = Fake("a", TryLater(7), Found(LYRICS))
    assert make(provider).lookup("lyrics", QUERY) == TryLater(7)
    assert make.rows() == []
    assert make(provider).lookup("lyrics", QUERY) == Found(LYRICS)


def test_cover_bytes_are_not_stored(make: Make) -> None:
    cover = Found(CoverPayload(b"picture-bytes", "caa"))
    provider = Fake("c", cover, kind="cover")
    assert make(provider).lookup("cover", QUERY) == cover
    assert make.rows() == [("c", provider.cache_key(QUERY), 1, None, None)]
    # Asking again is the only way to the bytes, and turned off there are none.
    assert make(provider).lookup("cover", QUERY) == cover
    assert len(provider.asked) == 2
    assert make(provider, enabled=False).lookup("cover", QUERY) == NotFound()


@pytest.mark.parametrize(
    "change",
    [
        lambda p: p | {"version": 0},
        lambda p: p | {"type": "Gone"},
        lambda p: p | {"fields": {"plain": "old"}},
        lambda p: p | {"fields": p["fields"] | {"extra": 1}},
        lambda p: [],
        None,
    ],
)
def test_a_row_for_another_payload_class_is_ignored(
    make: Make, change: Callable[[Any], Any] | None
) -> None:
    provider = Fake("a", Found(LYRICS))
    make(provider).lookup("lyrics", QUERY)
    stored = json.loads(make.rows()[0][3])
    payload = "not json" if change is None else json.dumps(change(stored))
    with make.db.write() as conn:
        conn.execute("UPDATE provider_cache SET payload = ?", (payload,))
    assert make(provider).lookup("lyrics", QUERY) == Found(LYRICS)
    assert len(provider.asked) == 2
    assert make(provider).lookup("lyrics", QUERY) == Found(LYRICS)
    assert len(provider.asked) == 2


def test_order_kind_and_first_found(make: Make) -> None:
    other = Fake("w", Found(LYRICS), kind="wiki")
    first, second, third = Fake("a", NotFound()), Fake("b", Found(LYRICS)), Fake("c", NotFound())
    assert make(other, first, second, third).lookup("lyrics", QUERY) == Found(LYRICS)
    assert [len(p.asked) for p in (other, first, second, third)] == [0, 1, 1, 0]


def test_try_later_moves_on_and_the_shortest_wait_wins(make: Make) -> None:
    providers = Fake("a", TryLater(30)), Fake("b", TryLater(5)), Fake("c", NotFound())
    assert make(*providers).lookup("lyrics", QUERY) == TryLater(5)
    assert [row[0] for row in make.rows()] == ["c"]
    last = Fake("d", Found(LYRICS))
    assert make(*providers, last).lookup("lyrics", QUERY) == Found(LYRICS)


def test_no_provider_is_not_found(make: Make) -> None:
    assert make().lookup("lyrics", QUERY) == NotFound()


def ask(url: str) -> Callable[[ProviderHttp], Result[Any]]:
    def fetch(http: ProviderHttp) -> Result[Any]:
        response = http.get(url)
        response.raise_for_status()
        response.json()
        return Found(LYRICS)

    return fetch


@pytest.mark.parametrize(
    ("body", "status", "reason"),
    [
        (b"not json", 200, "JSONDecodeError"),
        (httpx.ConnectError("secret-title"), 200, "ConnectError"),
        (httpx.ReadTimeout("secret-title"), 200, "ReadTimeout"),
        (b"", 400, "HTTPStatusError"),
        (b"", 503, "status 503"),
        (RuntimeError("secret-title"), 200, "RuntimeError"),
    ],
)
def test_failures_are_try_later_and_the_log_has_no_track(
    make: Make,
    recorded: Recorded,
    caplog: pytest.LogCaptureFixture,
    body: bytes | Exception,
    status: int,
    reason: str,
) -> None:
    url = "https://api.example.com/get?track=secret-title"
    recorded.add(url, body, status=status)
    caplog.set_level(logging.DEBUG)
    query = replace(QUERY, title="secret-title", artist="secret-artist")
    assert make(Fake("lrc", ask(url))).lookup("lyrics", query) == TryLater(60)
    assert f"provider lrc: try later ({reason})" in caplog.text
    assert "secret" not in caplog.text
    assert make.rows() == []


def test_a_broken_cache_key_does_not_stop_the_next_provider(make: Make) -> None:
    class Broken(Fake):
        def cache_key(self, q: TrackQuery) -> str:
            raise ValueError

    providers = Broken("a", NotFound()), Fake("b", Found(LYRICS))
    assert make(*providers).lookup("lyrics", QUERY) == Found(LYRICS)


def test_turned_off_answers_only_from_the_cache(make: Make) -> None:
    provider = Fake("a", Found(LYRICS))
    assert make(provider, enabled=False).lookup("lyrics", QUERY) == NotFound()
    assert provider.asked == []
    make(provider).lookup("lyrics", QUERY)
    assert make(provider, enabled=False).lookup("lyrics", QUERY) == Found(LYRICS)
    assert len(provider.asked) == 1


def test_turned_off_refuses_requests_outside_lookup(make: Make, recorded: Recorded) -> None:
    http = make(enabled=False).http("thumbnails")
    with pytest.raises(Exception, match="turned off"):
        http.get("https://example.com/a.jpg")
    assert recorded.requests == []


@pytest.mark.parametrize(
    ("answer", "expected"),
    [
        (Found(LYRICS), Found(LYRICS)),
        (NotFound(), NotFound()),
        (TryLater(9), TryLater(9)),
        (RuntimeError(), TryLater(60)),
    ],
)
def test_two_lookups_at_once_make_one_request(make: Make, answer: object, expected: object) -> None:
    started, release = threading.Event(), threading.Event()

    def slow(http: ProviderHttp) -> object:
        started.set()
        assert release.wait(5)
        return answer

    provider = Fake("a", slow)
    service = make(provider)
    results: list[object] = []
    threads = [
        threading.Thread(target=lambda: results.append(service.lookup("lyrics", QUERY)))
        for _ in range(2)
    ]
    threads[0].start()
    assert started.wait(5)
    threads[1].start()
    end = time.monotonic() + 5
    while not any(flight.waiters for flight in list(make.shared.flights.values())):
        assert time.monotonic() < end
        time.sleep(0.001)
    release.set()
    for thread in threads:
        thread.join(5)
    assert results == [expected, expected]
    assert len(provider.asked) == 1
    assert make.shared.flights == {}


def test_services_in_one_process_share_their_limits(db: Database, settings: Settings) -> None:
    first, second = ProviderService(db, settings), ProviderService(db, settings)
    assert first._shared is second._shared


def test_the_app_holds_a_service(app: FastAPI) -> None:
    assert isinstance(app.state.providers, ProviderService)
    assert app.state.providers.lookup("lyrics", QUERY) == NotFound()


def test_track_query_reads_a_row(db: Database) -> None:
    with db.write() as conn:
        track_id = make_track(conn, title="Quiet Harbor", artist="Sam", mb_release_id="abc")
    with db.read() as conn:
        query = track_query(conn, track_id, "album")
        assert track_query(conn, track_id + 1) is None
    assert query is not None
    assert (query.title, query.artist, query.mb_release_id, query.about) == (
        "Quiet Harbor",
        "Sam",
        "abc",
        "album",
    )
