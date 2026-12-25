"""The provider of similar artists. The answers are made up, in the shape of the real ones."""

import logging
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import pytest

from fig.config import Settings
from fig.db import Database
from fig.providers.base import Found, NotFound, Result, SimilarPayload, TrackQuery, TryLater
from fig.providers.http import Limits
from fig.providers.listenbrainz_artists import ALGORITHM, PROVIDER, SIMILAR
from fig.providers.registry import load_providers
from fig.providers.service import ProviderService, Shared
from tests.providers.fake import Recorded
from tests.similar.answers import (
    OTHER,
    THIS,
    VARIOUS,
    albums_url,
    artist,
    artists_url,
    group,
    similar,
    similar_url,
)

DAY = 24 * 3600
NEAR = [("Band Two", 1.0), ("Band Three", 0.25)]


def query(**given: Any) -> TrackQuery:
    return TrackQuery(track_id=1, **{"artist": "The Examples", **given})


def fetch(recorded: Recorded, q: TrackQuery) -> Result[SimilarPayload]:
    limits = Limits(sleep=lambda _: None)
    return PROVIDER.fetch(q, recorded.http(PROVIDER.name, PROVIDER.min_interval, limits))


@pytest.fixture
def answers(recorded: Recorded) -> Recorded:
    """THIS has similar artists. Asking for any other ID fails the test."""
    recorded.add(similar_url(THIS), similar(("Band Two", 800), ("Band Three", 200)))
    return recorded


def test_the_address() -> None:
    assert SIMILAR == "https://labs.api.listenbrainz.org/similar-artists/json"
    assert ALGORITHM == (
        "session_based_days_7500_session_300_contribution_5"
        "_threshold_10_limit_100_filter_True_skip_30"
    )
    assert PROVIDER in load_providers()


def test_the_id_of_the_tag_is_enough(answers: Recorded) -> None:
    result = fetch(answers, query(album="First", mb_artist_id=THIS.upper()))
    assert result == Found(SimilarPayload(NEAR))
    assert answers.urls == [similar_url(THIS)]


def test_the_best_come_first(recorded: Recorded) -> None:
    recorded.add(similar_url(THIS), similar(("Low", 5), ("High", 50), ("Middle", 10)))
    result = fetch(recorded, query(mb_artist_id=THIS))
    assert result == Found(SimilarPayload([("High", 1.0), ("Middle", 0.2), ("Low", 0.1)]))


def test_an_artist_without_similar_ones_is_not_found(recorded: Recorded) -> None:
    recorded.add(similar_url(THIS), [])
    assert fetch(recorded, query(mb_artist_id=THIS)) == NotFound()


# Without a tag.


def test_the_album_tells_two_artists_of_one_name_apart(answers: Recorded) -> None:
    groups = [
        group("First", THIS, "The Examples"),
        group("First Things", OTHER, "The Examples"),
        group("First", OTHER, "The Examples UK"),
    ]
    answers.add(albums_url("The Examples", "First"), {"release-groups": groups})
    assert fetch(answers, query(album="First")) == Found(SimilarPayload(NEAR))
    assert answers.urls[1:] == [similar_url(THIS)]  # no search by the name


def test_without_the_album_neither_of_them_is_taken(recorded: Recorded) -> None:
    both = {"artists": [artist(THIS, "The Examples"), artist(OTHER, "the examples")]}
    recorded.add(artists_url("The Examples"), both)
    assert fetch(recorded, query()) == NotFound()
    recorded.add(albums_url("The Examples", "Demo"), {"release-groups": []})
    assert fetch(recorded, query(album="Demo")) == NotFound()


def test_the_name_is_enough_when_one_artist_has_it(answers: Recorded) -> None:
    found = {"artists": [artist(OTHER, "The Examples UK"), artist(THIS, "The Exámples")]}
    answers.add(artists_url("The Examples"), found)
    assert fetch(answers, query()) == Found(SimilarPayload(NEAR))


@pytest.mark.parametrize(
    ("groups", "certain"),
    [
        # Two editions by one artist.
        ([group("First", THIS), group("First", THIS, kind="EP")], True),
        # An album by each of them with one title.
        ([group("First", THIS), group("First", OTHER)], False),
        ([group("First", THIS), group("First", OTHER, kind="Single")], False),
        # Another album tells whose the first one is.
        ([group("First", THIS), group("First", OTHER), group("Second", THIS)], True),
        # The library has an album by each.
        ([group("First", THIS), group("Second", OTHER)], False),
        ([group("First", THIS), group("Second", THIS)], True),
        ([group("Second", THIS)], True),
        ([group("First", "not an id")], False),
        ([group("First", VARIOUS)], False),
    ],
)
def test_all_albums_must_agree(answers: Recorded, groups: list[Any], certain: bool) -> None:
    url = albums_url("The Examples", "First", "Second")
    answers.add(url, {"release-groups": groups})
    result = fetch(answers, query(album="First", other_albums=("Second",)))
    assert result == (Found(SimilarPayload(NEAR)) if certain else NotFound())


def test_an_album_by_two_artists_together_names_neither(recorded: Recorded) -> None:
    pair = group("First", THIS, "Alex")
    pair["artist-credit"][0]["joinphrase"] = " & "
    pair["artist-credit"] += group("", OTHER, "Sam")["artist-credit"]
    recorded.add(albums_url("Alex & Sam", "First"), {"release-groups": [pair]})
    assert fetch(recorded, query(artist="Alex & Sam", album="First")) == NotFound()


@pytest.mark.parametrize("album", [{"compilation": True}, {"album_artist": "Sam"}])
def test_an_album_by_others_says_nothing_about_the_artist(
    recorded: Recorded, album: dict[str, Any]
) -> None:
    recorded.add(artists_url("The Examples"), {"artists": []})
    assert fetch(recorded, query(album="Mix", **album)) == NotFound()
    assert recorded.urls == [artists_url("The Examples")]


@pytest.mark.parametrize(
    "given",
    [
        {"artist": " "},
        {"artist": "various artists"},
        {"artist": "Various Artists", "mb_artist_id": VARIOUS},
        {"artist": "x" * 200},
    ],
)
def test_nobody_in_particular_is_not_asked_about(recorded: Recorded, given: dict[str, str]) -> None:
    assert fetch(recorded, query(album="First", **given)) == NotFound()
    assert recorded.requests == []


def test_no_more_than_five_albums_are_asked_about(recorded: Recorded) -> None:
    recorded.add(albums_url("The Examples", *"abcde"), {"release-groups": []})
    recorded.add(artists_url("The Examples"), {"artists": []})
    others = ("A", "x" * 200, " ", *"bcdefg")
    assert fetch(recorded, query(album="a", other_albums=others)) == NotFound()


def test_a_request_holds_the_artist_and_albums_alone(recorded: Recorded) -> None:
    recorded.add(albums_url("The Examples", "First"), {"release-groups": []})
    recorded.add(artists_url("The Examples"), {"artists": [artist(THIS, "The Examples")]})
    recorded.add(similar_url(THIS), [])
    fetch(recorded, query(album="First", title="Secret", year=1999, mb_recording_id=OTHER))
    assert len(recorded.requests) == 3
    for request in recorded.requests:
        assert set(request.headers) <= {"host", "user-agent"}
        assert request.method == "GET"


def test_the_cache_key_follows_what_is_asked() -> None:
    key = PROVIDER.cache_key
    assert key(query(mb_artist_id=THIS)) == key(query(artist="Sam", mb_artist_id=THIS.upper()))
    assert key(query(album="First")) == key(query(artist="the examples", album="FIRST"))
    different = [
        query(),
        query(mb_artist_id=THIS),
        query(mb_artist_id=OTHER),
        query(album="First"),
        query(album="First", other_albums=("Second",)),
        query(artist="Sam"),
    ]
    assert len({key(q) for q in different}) == len(different)


# Through the service.


class Services:
    def __init__(self, db: Database, settings: Settings, recorded: Recorded) -> None:
        self.db, self.recorded = db, recorded
        self.settings = replace(settings, providers_enabled=True)
        self.time = 1_000_000.0

    def lookup(self, q: TrackQuery) -> Result[SimilarPayload]:
        service = ProviderService(
            self.db,
            self.settings,
            providers=[PROVIDER],
            transport=self.recorded,
            resolve=self.recorded.resolve,
            shared=Shared(Limits(sleep=lambda _: None)),
            now=lambda: self.time,
        )
        return service.lookup("similar", q)


@pytest.fixture
def services(db: Database, settings: Settings, recorded: Recorded) -> Services:
    return Services(db, settings, recorded)


@pytest.mark.parametrize(
    ("body", "expected", "days"),
    [
        (similar(("Band Two", 4), ("Band Three", 1)), Found(SimilarPayload(NEAR)), 90),
        ([], NotFound(), 7),
    ],
)
def test_how_long_an_answer_is_kept(
    services: Services, recorded: Recorded, body: list[Any], expected: object, days: int
) -> None:
    recorded.add(similar_url(THIS), body)
    q = query(mb_artist_id=THIS)
    assert services.lookup(q) == expected
    services.time += days * DAY - 1
    assert services.lookup(q) == expected
    assert len(recorded.requests) == 1
    services.time += 1
    assert services.lookup(q) == expected
    assert len(recorded.requests) == 2


ITEM = similar(("Secret Band", 5))[0]


@pytest.mark.parametrize(
    ("body", "status"),
    [
        (b"", 403),
        (b"", 429),
        (b"", 400),
        (b"", 500),
        (b"", 503),
        (httpx.ReadTimeout("secret"), 200),
        (httpx.ConnectError("secret"), 200),
        (b"<!doctype html><p>Secret</p>", 200),
        (b"", 200),
        ({"results": [ITEM]}, 200),
        ([[ITEM]], 200),
        (["Secret"], 200),
        ([{"name": "Secret"}], 200),
        ([{"score": 5}], 200),
        ([ITEM, ITEM | {"name": None}], 200),
        ([ITEM, ITEM | {"score": "5"}], 200),
        ([ITEM | {"score": True}], 200),
        ([ITEM | {"score": 0}], 200),
        ([ITEM | {"score": -1}], 200),
        (b'[{"name": "Secret", "score": NaN}]', 200),
        (b'[{"name": "Secret", "score": Infinity}]', 200),
    ],
)
def test_no_clear_answer_is_try_later(
    services: Services,
    recorded: Recorded,
    caplog: pytest.LogCaptureFixture,
    body: Any,
    status: int,
) -> None:
    caplog.set_level(logging.DEBUG)
    recorded.add(albums_url("Secret", "Secret"), {"release-groups": [group("Secret", THIS)]})
    recorded.add(albums_url("Secret", "Secret"), {"release-groups": []})
    recorded.add(artists_url("Secret"), body, status=status)
    recorded.add(similar_url(THIS), body, status=status)
    q = query(artist="Secret", album="Secret")
    for _ in range(2):  # ListenBrainz gives no answer, and then MusicBrainz
        assert isinstance(services.lookup(q), TryLater)
    assert "provider listenbrainz-artists: try later" in caplog.text
    assert "secret" not in caplog.text.lower()
    with services.db.read() as conn:
        assert conn.execute("SELECT count(*) FROM provider_cache").fetchone()[0] == 0


def test_two_processes_ask_once_a_second_together(tmp_path: Path, recorded: Recorded) -> None:
    now = 1000.0
    asked: list[float] = []

    def sleep(seconds: float) -> None:
        nonlocal now
        now += seconds

    def limits() -> Limits:  # each with its own, on one file, as two processes have
        return Limits(clock=lambda: now, sleep=sleep, file=tmp_path / "locks" / "limits.json")

    recorded.add(similar_url(THIS), [])
    processes = [recorded.http(name, limits=limits()) for name in ("one", "other")]
    for http in processes * 2:
        http.get(similar_url(THIS))
        asked.append(now)
    assert asked == [1000.0, 1001.0, 1002.0, 1003.0]
