"""Limits in a file: between real processes, and between two Limits on one fake clock."""

import json
import threading
import time
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path

import pytest

from fig.config import Settings
from fig.db import Database
from fig.locks import exclusive
from fig.providers import http as provider_http
from fig.providers.base import Found, LyricsPayload, Result, TrackQuery
from fig.providers.http import Limits, ProviderHttp, Unavailable
from fig.providers.service import ProviderService, Shared
from tests.processes import Start
from tests.providers.fake import PUBLIC_ADDRESS, Recorded

INTERVAL = 0.05
HOST = {"host:example.com": 1.0}

# Answers every request with one status, and says when each was made.
ASK = f"""
import sys, time
from pathlib import Path
import httpx
from fig.config import Settings
from fig.db import Database
from fig.providers import http
from fig.providers.service import ProviderService

data, patient, status = Path(sys.argv[1]), sys.argv[2] == "True", int(sys.argv[3])
http.HOST_INTERVALS["example.com"] = {INTERVAL}

class Network(httpx.BaseTransport):
    def handle_request(self, request):
        print(time.monotonic(), flush=True)
        return httpx.Response(status, headers={{"retry-after": "30"}}, content=b"")

service = ProviderService(
    Database(data / "fig.db"), Settings(data_dir=data), providers=[], transport=Network(),
    resolve=lambda host, port, **_: [(2, 1, 6, "", ("{PUBLIC_ADDRESS}", port))], patient=patient,
)
print("ready", flush=True)
for line in sys.stdin:
    for _ in range(int(line)):
        try:
            service.http(sys.argv[4]).get("https://example.com/")
        except http.Unavailable as error:
            print(error.reason, flush=True)
"""


@pytest.mark.parametrize("patient", [False, True])
def test_two_processes_keep_one_hosts_interval_together(
    start: Start, tmp_path: Path, patient: bool
) -> None:
    each = 10
    processes = [
        start(ASK, tmp_path, False, 200, "a"),
        start(ASK, tmp_path, patient, 200, "b"),
    ]
    assert [process.hear() for process in processes] == ["ready", "ready"]
    begun = time.monotonic()
    for process in processes:
        process.tell(str(each))
    times = sorted(float(process.hear()) for process in processes for _ in range(each))
    # However late a process wakes, request n is never before slot n.
    for number, at in enumerate(times):
        assert at >= begun + number * INTERVAL


def test_a_429_in_one_process_stops_the_other(
    start: Start, tmp_path: Path, recorded: Recorded
) -> None:
    process = start(ASK, tmp_path, False, 429, "a")
    assert process.hear() == "ready"
    before = time.monotonic()
    process.tell("1")
    process.hear()  # the request
    assert process.hear() == "status 429"

    service = ProviderService(
        Database(tmp_path / "fig.db"),
        Settings(data_dir=tmp_path),
        providers=[],
        transport=recorded,
        resolve=recorded.resolve,
    )
    with pytest.raises(Unavailable, match="backing off") as error:
        service.http("b").get("https://example.com/")
    assert before + 30 - time.monotonic() <= error.value.seconds <= 30
    assert recorded.requests == []


class Clock:
    """One time for several processes, each with its own Limits on the same file."""

    def __init__(self, file: Path | None) -> None:
        self.time = 1000.0
        self.file = file

    def __call__(self) -> float:
        return self.time

    def limits(self, during: Callable[[], None] | None = None) -> Limits:
        """`during` runs once, when a wait has just begun."""
        todo = [] if during is None else [during]

        def sleep(seconds: float) -> None:
            wake = self.time + seconds
            if todo:
                todo.pop()()
            self.time = max(self.time, wake)

        return Limits(clock=self, sleep=sleep, file=self.file)


@pytest.fixture
def clock(tmp_path: Path) -> Clock:
    return Clock(tmp_path / "locks" / "limits.json")


def test_back_off_ends_for_both_at_the_time_given(clock: Clock) -> None:
    one, other = clock.limits(), clock.limits()
    one.block(HOST, 30)
    one.block(HOST, 5)  # a shorter one does not end it
    clock.time += 29
    with pytest.raises(Unavailable) as error:
        other.wait(HOST)
    assert error.value.seconds == 1
    clock.time += 1
    other.wait(HOST)


@pytest.mark.parametrize("patient", [False, True])
def test_a_429_during_the_wait_stops_the_waiting_one(clock: Clock, patient: bool) -> None:
    other = clock.limits()
    other.wait(HOST)
    waiting = clock.limits(during=lambda: other.block(HOST, 30))
    with pytest.raises(Unavailable, match="backing off"):
        waiting.wait(HOST, patient=patient)


@pytest.mark.parametrize("processes", [1, 2])
def test_a_request_goes_before_a_patient_one_that_waits(clock: Clock, processes: int) -> None:
    served = []

    def request() -> None:
        web.wait(HOST)
        served.append(("web", clock.time))

    if processes == 1:
        clock.file = None
    lookup = clock.limits(during=request)
    web = lookup if processes == 1 else clock.limits()
    web.wait(HOST)
    lookup.wait(HOST, patient=True)
    served.append(("lookup", clock.time))
    assert served == [("web", 1001.0), ("lookup", 1002.0)]


def test_a_patient_one_takes_no_slot_while_a_request_waits(clock: Clock) -> None:
    lookup, served = clock.limits(), []

    def background() -> None:
        lookup.wait(HOST, patient=True)
        served.append(clock.time)

    web = clock.limits(during=background)
    web.wait(HOST)
    web.wait(HOST)
    assert served == [1002.0]  # the request that waited had 1001


def test_a_patient_one_waits_longer_but_not_forever(clock: Clock) -> None:
    limits = clock.limits()
    slow = {"provider:slow": 30.0}
    limits.wait(slow)
    with pytest.raises(Unavailable):
        limits.wait(slow)
    limits.wait(slow, patient=True)
    assert clock.time == 1030
    slower = {"provider:slower": 90.0}
    limits.wait(slower)
    with pytest.raises(Unavailable) as error:
        limits.wait(slower, patient=True)
    assert error.value.seconds == 90
    assert clock.time == 1030  # it did not wait for nothing


def test_back_off_outlives_a_restart_of_fig(clock: Clock) -> None:
    clock.limits().block(HOST, 3600)
    with pytest.raises(Unavailable):
        clock.limits().wait(HOST)


def test_times_from_before_a_boot_are_ignored(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    clock.limits().block(HOST, 3600)
    monkeypatch.setattr(provider_http, "_boot_id", lambda: "another")
    clock.limits().wait(HOST)


def test_a_boot_is_noticed_without_a_boot_id(clock: Clock, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(provider_http, "_boot_id", lambda: "")
    clock.limits().block(HOST, 3600)
    clock.time = 5.0  # the clock starts anew
    clock.limits().wait(HOST)


@pytest.mark.parametrize("content", ["", "{", "[]", '{"boot": "x"}', "\x00" * 20])
def test_a_damaged_file_starts_anew(clock: Clock, content: str) -> None:
    assert clock.file is not None
    clock.limits().block(HOST, 3600)
    clock.file.write_text(content)
    clock.file.with_suffix(".tmp").write_text("left by a killed process")
    clock.limits().wait(HOST)
    clock.limits().block(HOST, 60)  # and is of use again
    with pytest.raises(Unavailable):
        clock.limits().wait(HOST)


def test_the_file_forgets_what_is_past(clock: Clock) -> None:
    assert clock.file is not None
    limits = clock.limits()
    for number in range(20):
        limits.wait({f"host:h{number}.example.com": 1.0})
    limits.block(HOST, 3)
    clock.time += 5
    limits.wait({"host:last": 1.0})
    data = json.loads(clock.file.read_text())
    assert (data["next"], data["blocked"]) == ({"host:last": clock.time + 1}, {})


def test_a_request_does_not_hang_on_a_stuck_process(
    clock: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert clock.file is not None
    monkeypatch.setattr(provider_http, "MAX_WAIT", 0.02)
    with (
        exclusive(clock.file.with_suffix(".lock"), 0),
        pytest.raises(Unavailable, match="Busy") as error,
    ):
        clock.limits().wait(HOST)
    assert error.value.seconds > 0


def test_no_request_without_a_record_of_it(clock: Clock) -> None:
    assert clock.file is not None
    clock.file.parent.write_text("a file where the folder should be")
    with pytest.raises(Unavailable, match="rate limits"):
        clock.limits().wait(HOST)


def test_services_share_limits_by_data_folder(
    settings: Settings, db: Database, tmp_path: Path
) -> None:
    elsewhere = replace(settings, data_dir=tmp_path / "other")
    first, second, third = (ProviderService(db, s) for s in (settings, settings, elsewhere))
    assert first._shared is second._shared
    assert first._shared is not third._shared
    assert not (settings.data_dir / "locks").exists()  # until something is asked


def test_a_lookup_does_not_wait_for_a_patient_one(
    settings: Settings, db: Database, recorded: Recorded
) -> None:
    started, release = threading.Event(), threading.Event()
    found = Found(LyricsPayload("words", None, False, "test"))

    class Slow:
        name, kind, min_interval = "slow", "lyrics", 0.0
        asked = 0

        def cache_key(self, q: TrackQuery) -> str:
            return "key"

        def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result[LyricsPayload]:
            self.asked += 1
            if self.asked == 1:
                started.set()
                assert release.wait(30)
            return found

    provider, shared = Slow(), Shared()

    def lookup(patient: bool) -> Result[LyricsPayload]:
        service = ProviderService(
            db,
            replace(settings, providers_enabled=True),
            providers=[provider],
            transport=recorded,
            shared=shared,
            patient=patient,
        )
        return service.lookup("lyrics", TrackQuery(track_id=1))

    background = threading.Thread(target=lookup, args=(True,))
    background.start()
    try:
        assert started.wait(30)
        assert lookup(False) == found
    finally:
        release.set()
        background.join()
