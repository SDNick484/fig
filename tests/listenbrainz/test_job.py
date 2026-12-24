from collections.abc import Callable
from dataclasses import replace

import httpx
import pytest
from fastapi import FastAPI

from fig.config import Settings
from fig.db import Database
from fig.jobs.worker import JobContext
from fig.listenbrainz import job
from tests.listenbrainz.conftest import NOW, Clock, Listener, Send
from tests.listenbrainz.fake import TOKEN_A, TOKEN_B, Dropped, FakeListenBrainz

LATER = NOW + 100  # after connecting


def started(fake: FakeListenBrainz) -> list[int]:
    return [listen["listened_at"] for _, listen in fake.stored]


def test_nothing_is_sent_for_a_listener_who_did_not_connect(
    alex: Listener, sam: Listener, fake: FakeListenBrainz, send: Send
) -> None:
    alex.connect(TOKEN_A)
    sam.play(at=LATER)
    asked = len(fake.requests)
    assert send(sam) is None
    assert send(alex) is None
    assert len(fake.requests) == asked


def test_each_token_carries_the_plays_of_its_own_profile(
    alex: Listener, sam: Listener, fake: FakeListenBrainz, send: Send
) -> None:
    alex.connect(TOKEN_A)
    sam.connect(TOKEN_B)
    of_alex = [alex.play(at=LATER) for _ in range(3)]
    of_sam = [sam.play(at=LATER) for _ in range(2)]
    send(sam)
    assert (fake.titles("alex_lb"), fake.titles("sam_lb")) == ([], of_sam)
    send(alex)
    assert (fake.titles("alex_lb"), fake.titles("sam_lb")) == (of_alex, of_sam)
    assert sam.account()["lastSentAt"] == NOW
    assert sam.account()["waiting"] == 0


def test_earlier_plays_go_only_when_asked_for(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock
) -> None:
    before = alex.play(at=NOW - 500)
    same_second = alex.play(at=NOW)
    alex.connect(TOKEN_A)
    after = alex.play(at=NOW + 1)
    late = alex.play(at=NOW - 50)  # waited in the browser until now
    send(alex)
    assert fake.titles("alex_lb") == [after]

    alex.disconnect()
    clock.time = NOW + 1000
    offline = alex.play(at=NOW + 900)
    send(alex)
    alex.connect(TOKEN_A)
    again = alex.play(at=NOW + 1100)
    send(alex)
    assert fake.titles("alex_lb") == [after, again]
    assert alex.account()["pastPlays"] == 4

    alex.past()
    send(alex)
    assert fake.titles("alex_lb") == [after, again, before, late, same_second, offline]
    assert alex.account()["pastPlays"] == 0


def test_a_play_that_waited_when_the_account_was_disconnected(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock
) -> None:
    alex.connect(TOKEN_A)
    alex.play(at=NOW + 5)
    alex.disconnect()
    clock.time = NOW + 10
    assert alex.connect(TOKEN_A)["pastPlays"] == 1
    send(alex)
    assert fake.stored == []


def test_another_account_starts_empty_and_a_return_sends_nothing_twice(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock
) -> None:
    alex.connect(TOKEN_A)
    first = alex.play(at=NOW + 5)
    send(alex)
    waiting = alex.play(at=NOW + 6)
    clock.time = NOW + 10
    account = alex.connect(TOKEN_B)
    assert (account["userName"], account["pastPlays"], account["lastSentAt"]) == ("sam_lb", 2, None)
    send(alex)
    assert fake.titles("sam_lb") == []
    alex.past()
    send(alex)
    assert fake.titles("sam_lb") == [first, waiting]

    account = alex.connect(TOKEN_A)
    assert (account["pastPlays"], account["lastSentAt"]) == (1, NOW)
    alex.past()
    send(alex)
    assert fake.titles("alex_lb") == [first, waiting]


def test_a_refused_token_stops_until_it_is_replaced(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock, store: Database
) -> None:
    alex.connect(TOKEN_A)
    first = alex.play(at=NOW + 5)
    del fake.accounts[TOKEN_A]
    assert send(alex) is None
    account = alex.account()
    assert (account["status"], account["waiting"]) == ("refused", 1)
    assert account["problem"]
    asked = len(fake.requests)
    second = alex.play(at=NOW + 6)
    send(alex)
    assert len(fake.requests) == asked

    # A new token of the same account goes on with what waits.
    clock.time = NOW + 50
    fake.accounts["new-token"] = "alex_lb"
    account = alex.connect("new-token")
    assert (account["status"], account["waiting"], account["pastPlays"]) == ("on", 2, 0)
    send(alex)
    assert fake.titles("alex_lb") == [first, second]


@pytest.mark.parametrize("trouble", [None, 400, 401, 429, 500, Dropped()])
def test_a_token_replaced_during_a_send(
    alex: Listener,
    fake: FakeListenBrainz,
    send: Send,
    clock: Clock,
    store: Database,
    trouble: int | Dropped | None,
) -> None:
    """The answer belongs to the old account, and says nothing about the new one."""
    alex.connect(TOKEN_A)
    first = alex.play(at=NOW + 5)
    clock.time = NOW + 10

    def replace_it() -> None:
        alex.connect(TOKEN_B)
        alex.play("for the new one", at=NOW + 20)

    # The check of the new token happens while the first request is on its way, and takes the
    # first entry of the script.
    fake.script = [None, trouble]
    fake.during = replace_it
    assert send(alex) is None  # and no delay of the old account holds up the new one
    assert fake.titles("sam_lb") == ["for the new one"]
    account = alex.account()
    assert (account["status"], account["userName"], account["problem"]) == ("on", "sam_lb", None)
    assert (account["waiting"], account["pastPlays"]) == (0, 1)
    with store.read() as conn:
        rows = conn.execute("SELECT user_name, event_id, sent_at FROM listenbrainz_sent")
        recorded = {tuple(row) for row in rows}
    assert ("sam_lb", "e2", NOW + 10) in recorded
    of_old = {row for row in recorded if row[0] == "alex_lb"}
    expected = {None: {("alex_lb", "e1", NOW + 10)}, 400: {("alex_lb", "e1", None)}}
    assert of_old == (set() if isinstance(trouble, Dropped) else expected.get(trouble, set()))
    if trouble is None:
        assert fake.titles("alex_lb") == [first]


def test_disconnecting_or_deleting_the_profile_during_a_send(
    alex: Listener, sam: Listener, fake: FakeListenBrainz, send: Send, store: Database
) -> None:
    alex.connect(TOKEN_A)
    alex.play(at=LATER)
    fake.during = lambda: alex.disconnect() and None
    assert send(alex) is None
    alex.connect(TOKEN_A)
    assert alex.account()["pastPlays"] == 0  # it arrived, and that is known

    def delete() -> None:
        with store.write() as conn:
            conn.execute("DELETE FROM profiles WHERE id = ?", (sam.id,))

    sam.connect(TOKEN_B)
    sam.play(at=LATER)
    fake.during = delete
    assert send(sam) is None


def test_failures_are_tried_again_after_growing_delays(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock
) -> None:
    alex.connect(TOKEN_A)
    title = alex.play(at=LATER)
    fake.script = [500, httpx.ConnectError("no"), httpx.ReadTimeout("slow"), 502, 503, 302, 403]
    for delay in (60, 300, 1800, 7200, 86400, 86400, 86400):
        assert send(alex) == delay
        asked = len(fake.requests)
        clock.time += delay - 1
        assert send(alex) == 1  # asked too early, by another play for example
        assert len(fake.requests) == asked
        account = alex.account()
        assert (account["status"], account["waiting"]) == ("on", 1)
        assert account["problem"]
        clock.time += 1
    assert send(alex) is None
    assert fake.titles("alex_lb") == [title]
    assert alex.account()["problem"] is None

    alex.play(at=LATER)
    fake.script = [500]
    assert send(alex) == 60  # from the start


def test_a_retry_time_from_a_wrong_clock_is_ignored(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock
) -> None:
    alex.connect(TOKEN_A)
    alex.play(at=LATER)
    clock.time += 10 * 86400
    fake.script = [500]
    assert send(alex) == 60
    clock.time = NOW
    assert send(alex) is None
    assert len(fake.stored) == 1


def test_a_connection_that_breaks_after_the_batch_arrived(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock
) -> None:
    alex.connect(TOKEN_A)
    titles = [alex.play(at=LATER + n, started_at=LATER + n - 100 if n else None) for n in range(3)]
    fake.script = [Dropped()]
    assert send(alex) == 60
    account = alex.account()
    assert (account["waiting"], account["lastSentAt"]) == (3, None)
    clock.time += 60
    assert send(alex) is None
    assert fake.titles("alex_lb") == titles * 2
    assert started(fake)[:3] == started(fake)[3:]
    assert alex.account()["waiting"] == 0


def test_the_pause_they_ask_for_is_not_a_failure(
    alex: Listener, fake: FakeListenBrainz, send: Send, clock: Clock
) -> None:
    alex.connect(TOKEN_A)
    alex.play(at=LATER)
    fake.headers = {"X-RateLimit-Reset-In": "8"}
    fake.script = [429, 429, 500]
    for seconds in (8, 8):
        assert send(alex) == seconds
        assert alex.account()["problem"] is None
        clock.time += seconds
    assert send(alex) == 60


def test_one_listeners_trouble_does_not_delay_another(
    alex: Listener, sam: Listener, fake: FakeListenBrainz, send: Send
) -> None:
    alex.connect(TOKEN_A)
    sam.connect(TOKEN_B)
    alex.play(at=LATER)
    title = sam.play(at=LATER)
    fake.headers = {"X-RateLimit-Reset-In": "3000"}
    fake.script = [429]
    assert send(alex) == 3000
    assert send(sam) is None
    assert fake.titles("sam_lb") == [title]


@pytest.mark.parametrize("bad", [[0], [36], [17, 18], [3, 20, 36]])
def test_a_play_they_refuse_does_not_hold_up_the_rest(
    alex: Listener, fake: FakeListenBrainz, send: Send, store: Database, bad: list[int]
) -> None:
    alex.connect(TOKEN_A)
    titles = [alex.play(at=LATER + n) for n in range(37)]
    fake.bad_titles = {titles[n] for n in bad}
    assert send(alex) is None
    assert fake.titles("alex_lb") == [t for t in titles if t not in fake.bad_titles]
    assert len(fake.batches) <= 2 + 8 * len(bad)  # halved, not one by one
    with store.read() as conn:
        rows = conn.execute("SELECT event_id FROM listenbrainz_sent WHERE sent_at IS NULL")
        assert {row["event_id"] for row in rows} == {f"e{n + 1}" for n in bad}
    account = alex.account()
    assert (account["waiting"], account["pastPlays"], account["problem"]) == (0, 0, None)
    asked = len(fake.requests)
    send(alex)
    assert len(fake.requests) == asked


def test_batches_have_a_most_of_plays_and_of_bytes(
    alex: Listener, fake: FakeListenBrainz, send: Send, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert (job.MOST_PLAYS, job.MOST_BYTES) == (500, 5_000_000)
    monkeypatch.setattr(job, "MOST_PLAYS", 5)
    monkeypatch.setattr(job, "MOST_BYTES", 20_000)
    alex.connect(TOKEN_A)
    titles = [alex.play(at=LATER + n) for n in range(7)]
    titles += [alex.play(f"{n}" + "x" * 8000, at=LATER + 10 + n) for n in range(5)]
    alex.play("y" * 10_240, at=LATER + 5)
    send(alex)
    assert fake.titles("alex_lb") == titles
    assert max(fake.batches) == 5
    assert max(len(body) for _, _, body in fake.requests) < 20_100
    assert alex.account()["waiting"] == 0


@pytest.mark.parametrize(
    ("length_ms", "needed"),
    [(None, 240), (0, 240), (20_000, 20), (40_000, 31), (200_000, 100), (900_000, 240)],
)
def test_the_start_of_a_play_from_before_it_was_recorded(
    alex: Listener, fake: FakeListenBrainz, send: Send, length_ms: int | None, needed: int
) -> None:
    alex.connect(TOKEN_A)
    alex.play(at=LATER, length_ms=length_ms)
    alex.play(at=LATER, length_ms=length_ms, started_at=LATER - 7)
    send(alex)
    assert started(fake) == [LATER - needed, LATER - 7]


def test_a_long_backlog_lets_other_jobs_go_first(
    alex: Listener,
    app: FastAPI,
    fake: FakeListenBrainz,
    settings: Settings,
    store: Database,
    monkeypatch: pytest.MonkeyPatch,
    clock: Clock,
) -> None:
    monkeypatch.setattr(job, "MOST_PLAYS", 1)
    alex.connect(TOKEN_A)
    for n in range(5):
        alex.play(at=LATER + n)
    claimed = app.state.jobs.claim()
    app.state.jobs.add("other", "", job.PRIORITY)
    times = iter([0.0, 0.0, 30.0, 61.0])
    job.send_plays(
        JobContext(store, settings), alex.id, fake.client(), now=clock, clock=lambda: next(times)
    )
    assert len(fake.stored) == 2
    app.state.jobs.finish(claimed)
    assert [app.state.jobs.claim().kind for _ in range(2)] == ["other", job.KIND]


def test_the_handler_does_nothing_with_providers_turned_off(
    alex: Listener,
    store: Database,
    settings: Settings,
    fake: FakeListenBrainz,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[Callable[..., object]] = []

    def connect(*_: object) -> object:
        calls.append(connect)
        return fake.client()

    monkeypatch.setattr(job, "connect_to_network", connect)
    alex.connect(TOKEN_A)
    alex.play()
    job.run(JobContext(store, replace(settings, providers_enabled=False)), str(alex.id))
    assert calls == []
    job.run(JobContext(store, settings), str(alex.id))
    assert calls == [connect]
