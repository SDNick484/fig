"""The lookup of covers for all albums that lack one: its routes and its job."""

import time
from collections.abc import Callable, Iterator
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from shutil import rmtree
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.covers import fetch_job, lookup_job
from fig.covers.chosen import choose_cover
from fig.covers.lookup_job import KIND, run_lookup, start_lookup
from fig.covers.store import CoverStore
from fig.db import Database, migrate
from fig.jobs.queue import JobQueue
from fig.jobs.registry import load_handlers
from fig.jobs.worker import JobContext, JobStopped, RetryLater
from fig.library.after_scan import AFTER_SCAN
from fig.providers.http import Limits
from fig.providers.service import ProviderService, Shared
from tests.covers.images import BLUE, picture
from tests.factories import make_track
from tests.providers.fake import Recorded

CAA = "https://coverartarchive.org/release"
IMAGE = picture(BLUE, size=(120, 120), format="JPEG")


class Time:
    """A clock that a sleep moves on. `during` runs in each sleep, before it does."""

    def __init__(self) -> None:
        self.time = 1000.0
        self.during: Callable[[], object] = lambda: None

    def __call__(self) -> float:
        return self.time

    def sleep(self, seconds: float) -> None:
        self.during()
        self.time += seconds


@pytest.fixture
def clock() -> Time:
    return Time()


@pytest.fixture
def limits(clock: Time) -> Limits:
    return Limits(clock=clock, sleep=clock.sleep)


@pytest.fixture
def network(limits: Limits, monkeypatch: pytest.MonkeyPatch) -> Iterator[Recorded]:
    """The job's requests go to the recorded answers."""
    fake = Recorded()

    def service(db: Database, settings: Settings, **given: Any) -> ProviderService:
        return ProviderService(
            db, settings, transport=fake, resolve=fake.resolve, shared=Shared(limits), **given
        )

    monkeypatch.setattr(lookup_job, "ProviderService", service)
    yield fake
    assert fake.unexpected == []


@pytest.fixture
def ctx(settings: Settings, db: Database) -> JobContext:
    (settings.music_dir / "x").touch()  # the library is there
    return JobContext(db, replace(settings, providers_enabled=True))


@pytest.fixture
def online(ctx: JobContext) -> Iterator[TestClient]:
    with TestClient(
        create_app(ctx.settings), headers={"X-Requested-With": "XMLHttpRequest"}
    ) as client:
        yield client


def mbid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012}"


def album(ctx: JobContext, number: int, network: Recorded | None = None, **answer: Any) -> int:
    """An album with a MusicBrainz ID, so that one request tells, and that answer."""
    path = f"{number}/1.flac"
    file = ctx.settings.music_dir / path
    file.parent.mkdir()
    file.write_bytes(b"audio")
    if network is not None:
        network.add(front(number), **answer)
    with ctx.db.write() as conn:
        return make_track(
            conn, path=path, album=f"Album {number}", artist="Band", mb_release_id=mbid(number)
        )


def front(number: int) -> str:
    return f"{CAA}/{mbid(number)}/front-1200"


def asked(network: Recorded) -> list[int]:
    return [int(httpx.URL(url).path.split("/")[2][-12:]) for url in network.urls]


def state(client: TestClient, method: str = "GET") -> dict[str, Any]:
    response = client.request(method, "/api/cover-lookup")
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


def progress(running: bool, done: int, total: int, found: int) -> dict[str, Any]:
    return {"running": running, "done": done, "total": total, "found": found}


def work(ctx: JobContext) -> int:
    """Run the jobs that are due as the worker would, and return how many there were."""
    count = 0
    while (job := ctx.jobs.claim()) is not None:
        count += 1
        try:
            load_handlers()[job.kind](ctx, job.key)
        except RetryLater as later:
            ctx.jobs.postpone(job, later.seconds)
        else:
            ctx.jobs.finish(job)
    return count


def test_it_finds_counts_and_ends(online: TestClient, ctx: JobContext, network: Recorded) -> None:
    album(ctx, 1, network, body=IMAGE)
    album(ctx, 2, network, status=404)
    album(ctx, 3, network, body=IMAGE)
    assert state(online) == progress(False, 0, 0, 0)
    assert state(online, "POST") == progress(True, 0, 3, 0)
    assert state(online, "POST") == progress(True, 0, 3, 0)  # a second person starts it too
    work(ctx)
    assert state(online) == progress(False, 3, 3, 2)
    assert asked(network) == [1, 2, 3]
    listed = online.get("/api/cover-albums").json()["albums"]
    assert [one["source"] for one in listed] == ["fetched", None, "fetched"]

    # What found nothing is left alone for 30 days.
    assert state(online, "POST") == progress(False, 0, 0, 0)
    with ctx.db.write() as conn:
        conn.execute("UPDATE provider_cache SET expires_at = ?", (time.time() - 1,))
    assert state(online, "POST") == progress(True, 0, 1, 0)


def test_nothing_but_a_request_starts_it(
    online: TestClient, ctx: JobContext, network: Recorded
) -> None:
    album(ctx, 1)
    assert KIND not in AFTER_SCAN
    for kind in AFTER_SCAN:
        if kind != "moodbar_backfill":
            ctx.jobs.add(kind, "")
    work(ctx)
    with TestClient(create_app(ctx.settings)) as restarted:
        assert state(restarted) == progress(False, 0, 0, 0)
    run_lookup(ctx, "")  # a job without a lookup does nothing
    assert ctx.jobs.get(KIND, "") is None
    assert network.requests == []


def test_it_works_in_parts_and_others_get_their_turn(
    online: TestClient, ctx: JobContext, network: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in (1, 2, 3):
        album(ctx, number, network, body=IMAGE)
    monkeypatch.setattr(lookup_job, "PART_SECONDS", -1.0)
    state(online, "POST")
    ctx.jobs.add("cover_check", "")
    kinds = []
    while (job := ctx.jobs.claim()) is not None:
        kinds.append(job.kind)
        load_handlers()[job.kind](ctx, job.key)
        assert state(online)["running"] is (state(online)["done"] < 3)
        ctx.jobs.finish(job)
    assert kinds == [KIND, "cover_check", KIND, KIND]
    assert state(online) == progress(False, 3, 3, 3)


def test_it_goes_on_after_a_restart(online: TestClient, ctx: JobContext, network: Recorded) -> None:
    for number in (1, 2, 3):
        album(ctx, number, network, body=IMAGE)
    state(online, "POST")

    def stop_the_app() -> None:
        if len(network.requests) == 1:
            raise JobStopped

    job = ctx.jobs.claim()
    assert job is not None
    with pytest.raises(JobStopped):
        run_lookup(JobContext(ctx.db, ctx.settings, stop_the_app), "")
    ctx.jobs.release()  # as the worker does
    with TestClient(create_app(ctx.settings)) as restarted:
        assert state(restarted) == progress(True, 1, 3, 1)
        work(ctx)
        assert state(restarted) == progress(False, 3, 3, 3)
    assert asked(network) == [1, 2, 3]


def test_an_album_that_kills_the_worker_is_given_up(
    online: TestClient, ctx: JobContext, network: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    for number in (1, 2):
        album(ctx, number, network, body=IMAGE)

    class Killed(BaseException):
        pass

    fetch = fetch_job.fetch_cover

    def deadly(ctx: JobContext, key: str, providers: ProviderService) -> Any:
        if "Album 1" in key:
            raise Killed
        return fetch(ctx, key, providers)

    monkeypatch.setattr(lookup_job, "fetch_cover", deadly)
    state(online, "POST")
    deaths = 0
    while state(online)["running"]:
        with ctx.db.write() as conn:
            conn.execute("UPDATE jobs SET run_at = 0")
        try:
            work(ctx)
        except Killed:
            deaths += 1
            ctx.jobs.recover()
    assert deaths == 3
    assert state(online) == progress(False, 2, 2, 1)


def test_stopping_takes_effect_during_a_wait(
    online: TestClient, ctx: JobContext, network: Recorded, clock: Time
) -> None:
    for number in (1, 2, 3):
        album(ctx, number, network, body=IMAGE)
    state(online, "POST")
    clock.during = lambda: state(online, "DELETE")  # the wait before the second request
    began = clock.time
    work(ctx)
    assert asked(network) == [1]
    assert clock.time - began <= 1.0
    assert state(online) == progress(False, 1, 3, 1)
    assert ctx.jobs.get(KIND, "") is None


def test_the_app_can_stop_during_a_wait(
    online: TestClient, ctx: JobContext, network: Recorded, clock: Time
) -> None:
    for number in (1, 2):
        album(ctx, number, network, body=IMAGE)
    state(online, "POST")
    stopping = []

    def pause() -> None:
        if stopping:
            raise JobStopped

    clock.during = lambda: stopping.append(True)
    with pytest.raises(JobStopped):
        run_lookup(JobContext(ctx.db, ctx.settings, pause), "")
    assert asked(network) == [1]


def test_started_again_while_the_old_one_is_at_work(
    online: TestClient, ctx: JobContext, network: Recorded, clock: Time
) -> None:
    for number in (1, 2, 3):
        album(ctx, number, network, body=IMAGE)
    state(online, "POST")

    def again() -> None:
        clock.during = lambda: None
        state(online, "DELETE")
        assert state(online, "POST") == progress(True, 0, 2, 0)

    clock.during = again
    assert work(ctx) == 2
    assert asked(network) == [1, 2, 3]
    assert state(online) == progress(False, 2, 2, 2)


def test_a_search_goes_ahead_of_it(
    online: TestClient, ctx: JobContext, network: Recorded, clock: Time, limits: Limits
) -> None:
    mb = "https://musicbrainz.org/ws/2/release-group/"
    order: list[str] = []
    for number in (1, 2):
        with ctx.db.write() as conn:
            make_track(conn, album=f"Album {number}", artist="Band")
        query = f'releasegroup:"Album {number}" AND artist:"Band"'
        params: dict[str, str | int] = {"query": query, "fmt": "json", "limit": 100}
        network.add(str(httpx.URL(mb, params=params)), {"release-groups": []})
    state(online, "POST")

    def someone_searches() -> None:
        clock.during = lambda: None
        limits.wait({"host:musicbrainz.org": 1.0})  # sleeps until its turn
        order.append(f"search after {len(network.requests)}")

    clock.during = someone_searches
    work(ctx)
    assert order == ["search after 1"]
    assert len(network.requests) == 2
    assert clock.time == 1002.0  # the search took the second slot, and the lookup the third


def test_a_provider_that_is_away_is_waited_for(
    online: TestClient, ctx: JobContext, network: Recorded, clock: Time
) -> None:
    album(ctx, 1)
    network.add(front(1), status=500)
    network.add(front(1), IMAGE)
    album(ctx, 2, network, body=IMAGE)
    state(online, "POST")
    assert work(ctx) == 1
    job = ctx.jobs.get(KIND, "")
    assert job is not None
    assert 50 < job.run_at - time.time() <= 60
    assert job.attempts == 0
    assert state(online) == progress(True, 0, 2, 0)
    ctx.jobs.hurry(KIND, "")
    work(ctx)
    assert asked(network) == [1, 2, 1]  # the others are not held up
    assert state(online) == progress(False, 2, 2, 2)


def test_failures_in_a_row_wait_longer_and_an_album_is_given_up(
    online: TestClient, ctx: JobContext, network: Recorded
) -> None:
    album(ctx, 1, network, body=httpx.ConnectTimeout("slow"))
    state(online, "POST")
    waits = []
    while state(online)["running"]:
        ctx.jobs.hurry(KIND, "")
        try:
            run_lookup(ctx, "")
        except RetryLater as later:
            waits.append(later.seconds)
    assert waits == [60, 600, 3600]
    assert state(online) == progress(False, 1, 1, 0)
    assert state(online, "POST") == progress(True, 0, 1, 0)  # nobody said that there is none


def test_what_the_provider_asks_for_is_kept_and_a_new_start_does_not_wait(
    online: TestClient, ctx: JobContext, network: Recorded
) -> None:
    album(ctx, 1, network, status=503, headers={"retry-after": "7200"})
    state(online, "POST")
    work(ctx)
    job = ctx.jobs.get(KIND, "")
    assert job is not None
    assert job.run_at - time.time() > 7100
    assert state(online, "DELETE")["running"] is False
    assert state(online, "POST")["running"] is True
    job = ctx.jobs.get(KIND, "")
    assert job is not None
    assert job.run_at == 0


def test_an_unexpected_error_does_not_end_it(
    online: TestClient, ctx: JobContext, network: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    album(ctx, 1, network, body=IMAGE)

    def full(self: CoverStore, data: bytes) -> str:
        raise OSError("disk full")

    with monkeypatch.context() as patch:
        patch.setattr(CoverStore, "put", full)
        state(online, "POST")
        work(ctx)
    assert state(online) == progress(True, 0, 1, 0)
    ctx.jobs.hurry(KIND, "")
    work(ctx)
    assert state(online) == progress(False, 1, 1, 1)


def test_a_job_that_failed_for_good_is_not_running(
    online: TestClient, ctx: JobContext, network: Recorded
) -> None:
    album(ctx, 1, network, body=IMAGE)
    state(online, "POST")
    queue = JobQueue(ctx.db, retry_delays=())
    job = queue.claim()
    assert job is not None
    queue.fail(job.id, job.run, "broken")
    assert state(online) == progress(False, 0, 1, 0)
    assert state(online, "POST") == progress(True, 0, 1, 0)
    work(ctx)
    assert state(online) == progress(False, 1, 1, 1)


def test_albums_that_change_meanwhile(
    online: TestClient, ctx: JobContext, network: Recorded
) -> None:
    gone, renamed, chosen, local = (album(ctx, number) for number in (1, 2, 3, 4))
    album(ctx, 5, network, body=IMAGE)
    state(online, "POST")
    with ctx.db.write() as conn:
        conn.execute("UPDATE tracks SET missing_since = 1 WHERE id = ?", (gone,))
        conn.execute("UPDATE tracks SET album = 'Other' WHERE id = ?", (renamed,))
    store = CoverStore(ctx.settings.data_dir / "covers", ctx.settings.music_dir)
    with closing(ctx.db.connect()) as conn:
        choose_cover(conn, store, chosen, picture())
    (ctx.settings.music_dir / "4/cover.png").write_bytes(picture())  # nobody has looked yet
    assert local
    album(ctx, 6)  # new, and so not in this lookup
    work(ctx)
    assert asked(network) == [5]
    assert state(online) == progress(False, 5, 5, 1)


def test_what_is_on_the_list(online: TestClient, ctx: JobContext, network: Recorded) -> None:
    with ctx.db.write() as conn:
        for columns in ({"album": ""}, {"album": " ", "artist": "Band"}, {"album": "Nameless"}):
            make_track(conn, **columns)
        make_track(conn, album="Gone", artist="Band", missing_since=1)
        covered = make_track(conn, album="Covered", artist="Band")
        conn.execute(
            "INSERT INTO covers (track_id, hash, source) VALUES (?, 'x', 'folder')", (covered,)
        )
    assert state(online, "POST") == progress(False, 0, 0, 0)
    assert ctx.jobs.get(KIND, "") is None


def test_a_library_that_is_away_is_waited_for(
    online: TestClient, ctx: JobContext, network: Recorded
) -> None:
    album(ctx, 1)
    state(online, "POST")
    for path in ctx.settings.music_dir.iterdir():
        rmtree(path) if path.is_dir() else path.unlink()
    work(ctx)
    assert state(online) == progress(True, 0, 1, 0)
    assert network.requests == []


def test_with_providers_off(
    client: TestClient, online: TestClient, ctx: JobContext, network: Recorded
) -> None:
    album(ctx, 1)
    reply = client.post("/api/cover-lookup")
    assert (reply.status_code, reply.json()["error"]["code"]) == (409, "providers_off")
    assert ctx.jobs.get(KIND, "") is None
    # Turned off while a lookup was running: it ends, and does not go on by itself later.
    state(online, "POST")
    work(JobContext(ctx.db, replace(ctx.settings, providers_enabled=False)))
    assert state(client) == progress(False, 0, 1, 0)
    work(ctx)
    assert state(client, "DELETE") == progress(False, 0, 1, 0)
    assert network.requests == []


def test_1500_albums_are_listed_quickly(tmp_path: Path) -> None:
    db = Database(tmp_path / "fig.db")
    migrate(db)
    with db.write() as conn:
        for number in range(1500):
            make_track(conn, album=f"Album {number}", artist="Band")
    taken = []
    while len(taken) < 5 and not (taken and taken[-1] < 0.6):
        with db.write() as conn:
            conn.execute("DELETE FROM cover_lookup")
        start = time.perf_counter()
        start_lookup(db, JobQueue(db))
        taken.append(time.perf_counter() - start)
    assert taken[-1] < 0.6, taken
