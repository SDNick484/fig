"""What the library and the cache know about similar artists, the job, and the route."""

import logging
import sqlite3
import time
from collections.abc import Iterator
from dataclasses import replace
from functools import partial
from typing import Any

import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.jobs.queue import JobQueue
from fig.jobs.registry import HANDLERS, load_handlers
from fig.jobs.worker import JobContext, JobStopped, RetryLater, _run_job
from fig.providers.base import Found, NotFound, SimilarPayload
from fig.providers.cache import ProviderCache
from fig.providers.http import Limits, ProviderHttp
from fig.providers.listenbrainz_artists import PROVIDER
from fig.providers.service import ProviderService, Shared
from fig.similar import job
from fig.similar.artists import queries, related, switch, switched_on
from tests.providers.fake import Recorded
from tests.similar.answers import (
    OTHER,
    THIS,
    albums_url,
    artist,
    artists_url,
    group,
    similar,
    similar_url,
)
from tests.similar.helpers import World

NEXT = "/api/similar/next"
SETTINGS = "/api/similar/settings"


def turn(db: Database, on: bool) -> None:
    with db.write() as conn:
        switch(conn, on)


def answer(db: Database, name: str, *artists: tuple[str, float]) -> None:
    """Put an answer into the cache, or "not found" without any artists."""
    with db.read() as conn:
        query = queries(conn, [name])[name]
    found = Found(SimilarPayload(list(artists))) if artists else NotFound()
    ProviderCache(db).put(PROVIDER.name, PROVIDER.cache_key(query), found, "similar")


def jobs(db: Database) -> list[str]:
    with db.read() as conn:
        rows = conn.execute("SELECT key FROM jobs WHERE kind = ? ORDER BY id", (job.KIND,))
        return [row["key"] for row in rows]


# Who is meant.


def ask(world: World, *names: str) -> dict[str, tuple[Any, ...]]:
    with world.db.read() as conn:
        return {
            name: (q.track_id, q.mb_artist_id, q.album, *q.other_albums)
            for name, q in queries(conn, names).items()
        }


def test_a_tagged_track_speaks_for_the_name(world: World) -> None:
    first = world.track(artist="Bänd", album="First")
    world.track(artist="BAND", album="Second", mb_artist_id=THIS)
    assert ask(world, "band", "unknown") == {"band": (first, THIS, "First", "Second")}


def test_two_tagged_artists_of_one_name_are_left_out(world: World) -> None:
    world.track(artist="Band", mb_artist_id=THIS)
    world.track(artist="band", mb_artist_id=OTHER)
    assert ask(world, "band") == {}


def test_only_their_own_albums_are_named(world: World) -> None:
    first = world.track(artist="Band", album="Mix", compilation_tag=True)
    world.track(artist="Band", album="Guest", album_artist="Sam")
    world.track(artist="Band", album="Own", album_artist="band")
    world.track(artist="Band", album="own")
    world.track(artist="Band", album="")
    assert ask(world, "band") == {"band": (first, "", "Own")}
    alone = world.track(artist="Sam", album="Mix", compilation_tag=True)
    assert ask(world, "sam") == {"sam": (alone, "", "")}


# From the cache.


def read(world: World, *names: str) -> dict[str, dict[str, float]]:
    with world.db.read() as conn:
        return related(conn, names)


def test_related_reads_the_cache(world: World) -> None:
    for name in ("Bänd", "Nobody", "Later"):
        world.track(artist=name)
    answer(world.db, "band", ("Sám", 1.0), ("Alex", 0.5), ("sam", 0.25))
    answer(world.db, "nobody")
    # Of two artists named Sam, the less similar one counts.
    assert read(world, "band", "nobody", "later") == {"band": {"sam": 0.25, "alex": 0.5}}


def test_typographic_names_match_plain_tags(world: World) -> None:
    world.track(artist="Band")
    answer(world.db, "band", ("Alex\u2019s Hi\u2010Fi", 1.0))
    names = read(world, "band")["band"]
    assert names["alex's hi-fi"] == names["alex\u2019s hi\u2010fi"] == 1.0


def test_an_expired_or_damaged_answer_is_none(world: World) -> None:
    world.track(artist="Band")
    answer(world.db, "band", ("Sam", 1.0))
    for change in ("expires_at = 5", "expires_at = NULL, payload = replace(payload, '1.0', '[]')"):
        with world.db.write() as conn:
            conn.execute(f"UPDATE provider_cache SET {change}")  # noqa: S608
        assert read(world, "band") == {}


# The job.


@pytest.fixture
def online(settings: Settings) -> Settings:
    return replace(settings, providers_enabled=True)


@pytest.fixture
def network(recorded: Recorded, monkeypatch: pytest.MonkeyPatch) -> Recorded:
    """The job's requests go to the recorded answers."""
    shared = Shared(Limits(sleep=lambda _: None))
    service = partial(ProviderService, transport=recorded, resolve=recorded.resolve, shared=shared)
    monkeypatch.setattr(job, "ProviderService", service)
    return recorded


def test_the_job_fills_the_cache(online: Settings, world: World, network: Recorded) -> None:
    turn(world.db, True)
    track = world.track(artist="Band", mb_artist_id=THIS)
    network.add(similar_url(THIS), similar(("Sam", 10), ("Alex", 5)))
    context = JobContext(world.db, online)
    for _ in range(2):
        job.run(context, str(track))
    assert read(world, "band") == {"band": {"sam": 1.0, "alex": 0.5}}
    assert len(network.requests) == 1
    assert load_handlers()[job.KIND] is job.run


def test_the_library_has_albums_by_two_artists_of_one_name(
    online: Settings, world: World, network: Recorded
) -> None:
    turn(world.db, True)
    first = world.track(artist="The Examples", album="First")
    world.track(artist="The Examples", album="Second")
    groups = [group("First", THIS), group("Second", OTHER)]
    network.add(albums_url("The Examples", "First", "Second"), {"release-groups": groups})
    job.run(JobContext(world.db, online), str(first))
    assert read(world, "the examples") == {}
    with world.db.read() as conn:
        assert conn.execute("SELECT found FROM provider_cache").fetchone()["found"] == 0


@pytest.mark.parametrize(("asked", "waits"), [("7", 3600), ("7200", 7200)])
def test_a_job_without_an_answer_waits(
    online: Settings, world: World, network: Recorded, asked: str, waits: int
) -> None:
    turn(world.db, True)
    track = world.track(artist="Band", mb_artist_id=THIS)
    network.add(similar_url(THIS), status=503, headers={"retry-after": asked})
    with pytest.raises(RetryLater) as later:
        job.run(JobContext(world.db, online), str(track))
    assert later.value.seconds == waits


@pytest.mark.parametrize(("on", "providers"), [(False, True), (True, False)])
def test_a_waiting_job_asks_nothing_while_it_is_off(
    online: Settings, world: World, network: Recorded, on: bool, providers: bool
) -> None:
    turn(world.db, on)
    track = world.track(artist="Band", mb_artist_id=THIS)
    settings = replace(online, providers_enabled=providers)
    job.run(JobContext(world.db, settings), str(track))
    assert network.requests == []


def test_turning_it_off_stops_a_running_job_before_its_next_request(
    online: Settings, world: World, network: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    turn(world.db, True)
    track = world.track(artist="Band")
    network.add(artists_url("Band"), {"artists": [artist(THIS, "Band")]})
    answered = network.handle_request

    def turned_off_meanwhile(request: Any) -> Any:
        turn(world.db, False)
        return answered(request)

    monkeypatch.setattr(network, "handle_request", turned_off_meanwhile)
    job.run(JobContext(world.db, online), str(track))
    assert network.urls == [artists_url("Band")]


@pytest.mark.parametrize("key", ["999", "ambiguous"])
def test_a_job_that_became_pointless_ends(
    online: Settings, world: World, network: Recorded, key: str
) -> None:
    turn(world.db, True)
    track = world.track(artist="Band", mb_artist_id=THIS)
    world.track(artist="Band", mb_artist_id=OTHER)
    job.run(JobContext(world.db, online), str(track) if key == "ambiguous" else key)
    assert network.requests == []


def test_a_stop_of_the_app_ends_the_job(online: Settings, world: World, network: Recorded) -> None:
    turn(world.db, True)
    track = world.track(artist="Band")

    def pause() -> None:
        raise JobStopped

    with pytest.raises(JobStopped):
        job.run(JobContext(world.db, online, pause), str(track))
    assert network.requests == []


@pytest.mark.parametrize(
    ("body", "status"),
    [(similar(("Secret Two", 5)), 200), (b"secret page", 200), (b"", 503), (b"", 404)],
)
def test_no_log_line_or_job_holds_an_artist(
    online: Settings,
    world: World,
    network: Recorded,
    caplog: pytest.LogCaptureFixture,
    body: Any,
    status: int,
) -> None:
    caplog.set_level(logging.DEBUG)
    turn(world.db, True)
    track = world.track(artist="Secret")
    network.add(artists_url("Secret"), {"artists": [artist(THIS, "Secret")]})
    network.add(similar_url(THIS), body, status=status)
    queue = JobQueue(world.db)
    queue.add(job.KIND, str(track))
    claimed = queue.claim()
    assert claimed is not None
    _run_job(queue, claimed, HANDLERS, JobContext(world.db, online))
    assert len(network.requests) == 2
    assert "secret" not in caplog.text.lower()
    left = queue.get(job.KIND, str(track))
    if isinstance(body, list):
        assert left is None
    else:
        assert left is not None
        assert (left.state, left.attempts, left.error) == ("queued", 0, None)
        assert left.run_at > time.time() + 3500


# The routes.


@pytest.fixture
def house(online: Settings, monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    """fig with providers on. No route may make a request."""

    def refuse(*_: object, **__: object) -> None:
        pytest.fail("a request to a provider")

    monkeypatch.setattr(ProviderHttp, "get", refuse)
    monkeypatch.setattr(ProviderHttp, "send", refuse)
    with TestClient(create_app(online), headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        yield client


def pick(client: TestClient, world: World, seeds: list[int]) -> dict[str, Any]:
    ask = {"count": 5, "seeds": seeds, "upcoming": [], "recent": [], "skipped": []}
    reply = client.post(NEXT, json=ask, headers={"X-Fig-Profile": str(world.profile)})
    assert reply.status_code == 200, reply.text
    result: dict[str, Any] = reply.json()
    return result


def test_the_switch(house: TestClient, db: Database) -> None:
    off, on = ({"similarArtists": value, "disabled": False} for value in (False, True))
    assert house.get(SETTINGS).json() == off
    for value, expected in ((True, on), (True, on), (False, off), (True, on)):
        reply = house.put(SETTINGS, json={"similarArtists": value})
        assert (reply.status_code, reply.json()) == (200, expected)
        assert house.get(SETTINGS).json() == expected


def test_the_switch_with_providers_off(client: TestClient) -> None:
    assert client.get(SETTINGS).json() == {"similarArtists": False, "disabled": True}
    reply = client.put(SETTINGS, json={"similarArtists": True})
    assert reply.json() == {"similarArtists": True, "disabled": True}


@pytest.mark.parametrize("bad", [{}, {"similarArtists": "yes"}, {"similarArtists": 1}, []])
def test_a_bad_change_is_refused(house: TestClient, db: Database, bad: object) -> None:
    reply = house.put(SETTINGS, json=bad)
    assert (reply.status_code, reply.json()["error"]["code"]) == (400, "bad_request")
    with db.read() as conn:
        assert not switched_on(conn)


def test_a_top_up_asks_for_what_is_lacking(house: TestClient, world: World) -> None:
    turn(world.db, True)
    known, nobody, new, spare = (
        world.track(artist=name, year=year)
        for name, year in (("Band", 1970), ("Nobody", 1970), ("New", 1970), ("Sam", 2000))
    )
    answer(world.db, "band", ("Sam", 1.0))
    answer(world.db, "nobody")
    reply = pick(house, world, [known])
    assert (reply["trackIds"], reply["artists"]) == ([spare], "on")
    assert reply["reasons"] == {str(spare): [{"kind": "similarArtist", "name": "Band"}]}
    assert jobs(world.db) == []
    for _ in range(2):  # the second one finds the job there
        assert pick(house, world, [known, nobody, new])["artists"] == "looking"
        assert jobs(world.db) == [str(new)]
    answer(world.db, "new")
    assert pick(house, world, [known, nobody, new])["artists"] == "on"


def test_a_job_that_waits_after_a_failure_keeps_its_delay(house: TestClient, world: World) -> None:
    turn(world.db, True)
    track = world.track(artist="Band")
    pick(house, world, [track])
    queue = JobQueue(world.db, retry_delays=())
    claimed = queue.claim()
    assert claimed is not None
    assert pick(house, world, [track])["artists"] == "looking"  # while it runs
    queue.postpone(claimed, 3600)
    before = queue.get(job.KIND, str(track))
    assert before is not None
    assert not before.again
    assert pick(house, world, [track])["artists"] == "looking"
    assert queue.get(job.KIND, str(track)) == before
    assert queue.claim() is None
    with world.db.write() as conn:
        conn.execute("UPDATE jobs SET state = 'failed'")
    assert pick(house, world, [track])["artists"] == "on"  # nothing waits any more
    failed = queue.get(job.KIND, str(track))
    assert failed is not None
    assert failed.state == "failed"


def test_fifty_at_most(house: TestClient, world: World) -> None:
    turn(world.db, True)
    tracks = world.tracks(60, album="Demo")
    for _ in range(2):
        assert pick(house, world, tracks)["artists"] == "looking"
        assert jobs(world.db) == [str(track) for track in tracks[:50]]
    answer(world.db, "artist 1")  # and then one more has its turn
    pick(house, world, tracks)
    assert jobs(world.db)[50:] == [str(tracks[50])]


@pytest.mark.parametrize("providers", [True, False])
def test_off_uses_and_queues_nothing(
    settings: Settings, world: World, house: TestClient, client: TestClient, providers: bool
) -> None:
    """The switch is off, or it is on and providers are off."""
    turn(world.db, not providers)
    start, new, _ = (
        world.track(artist=name, year=year)
        for name, year in (("Band", 1970), ("New", 1970), ("Sam", 2000))
    )
    answer(world.db, "band", ("Sam", 1.0))
    reply = pick(house if providers else client, world, [start, new])
    assert reply == {
        "trackIds": [],
        "reasons": {},
        "artists": "off" if providers else "disabled",
    }
    assert jobs(world.db) == []


def test_picks_do_not_wait_for_a_busy_database(
    online: Settings, world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The jobs are added after the answer, so a scan that writes cannot hold it up."""
    turn(world.db, True)
    track = world.track(artist="Band")

    def locked(*_: object) -> None:
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(JobQueue, "add_new", locked)
    headers = {"X-Requested-With": "XMLHttpRequest"}
    app = create_app(online)
    with TestClient(app, headers=headers, raise_server_exceptions=False) as client:
        assert pick(client, world, [track])["artists"] == "looking"
