"""send(), and what test_http.py leaves of get(), the transport, and the limits."""

import gzip
import logging
import socket
from collections.abc import Iterator

import httpx
import pytest

from fig import __version__
from fig.providers import http as provider_http
from fig.providers.http import Limits, ProviderHttp, PublicOnlyTransport, Unavailable, is_public
from tests.providers.fake import PUBLIC_ADDRESS, Recorded

URL = "https://api.example.com/thing"
OTHER = "https://other.example.com/thing"
MUSICBRAINZ = "https://musicbrainz.org/ws/2/release-group"
TOKEN = {"Authorization": "Token made-up"}
# Globally routable, like PUBLIC_ADDRESS. Nothing connects to them.
MORE_PUBLIC = ["8.8.8.8", "9.9.9.9", "8.8.4.4"]


class Clock:
    def __init__(self) -> None:
        self.time = 1000.0
        self.slept: list[float] = []

    def __call__(self) -> float:
        return self.time

    def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.time += seconds

    def limits(self) -> Limits:
        return Limits(clock=self, sleep=self.sleep)


class Ticking:
    """Stands in for the time module: each look at the clock is `step` seconds later."""

    def __init__(self, step: float) -> None:
        self.step = step
        self.now = 0.0

    def monotonic(self) -> float:
        self.now += self.step
        return self.now


class BreaksOff(httpx.SyncByteStream):
    def __iter__(self) -> Iterator[bytes]:
        yield b"the first part"
        raise httpx.ReadError("cut")


class Fixed(httpx.BaseTransport):
    """Answers every request with one response, and counts what was closed."""

    def __init__(self, response: httpx.Response | None = None) -> None:
        self.response = response
        self.closed = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        assert self.response is not None
        return self.response

    def close(self) -> None:
        self.closed += 1


def unavailable(http: ProviderHttp, method: str, url: str = URL) -> Unavailable:
    with pytest.raises(Unavailable) as error:
        if method == "get":
            http.get(url)
        else:
            http.send("POST", url, TOKEN, b"{}")
    return error.value


# send()


def test_send_carries_the_method_the_headers_and_the_content(recorded: Recorded) -> None:
    recorded.add(URL, {"ok": True})
    response = recorded.http().send(
        "POST", URL, {**TOKEN, "Content-Type": "application/json"}, b'{"n": 1}'
    )
    assert response.status_code == 200
    assert response.json() == {"ok": True}
    [request] = recorded.requests
    assert request.method == "POST"
    assert request.read() == b'{"n": 1}'
    assert dict(request.headers) == {
        "host": "api.example.com",
        "user-agent": f"fig/{__version__} (https://github.com/SDNick484/fig)",
        "authorization": "Token made-up",
        "content-type": "application/json",
        "content-length": "8",
    }
    assert request.url.host == PUBLIC_ADDRESS
    assert request.extensions["sni_hostname"] == "api.example.com"


def test_send_takes_the_default_timeouts_or_the_callers(recorded: Recorded) -> None:
    recorded.add(URL)
    http = recorded.http()
    http.send("GET", URL, {})
    http.send("GET", URL, {}, timeout=httpx.Timeout(30.0, connect=2.0))
    first, second = (request.extensions["timeout"] for request in recorded.requests)
    assert (first["connect"], first["read"]) == (5.0, 10.0)
    assert (second["connect"], second["read"]) == (2.0, 30.0)


@pytest.mark.parametrize("status", [200, 401, 404, 429, 500, 503])
def test_send_returns_the_answer_whatever_its_status(recorded: Recorded, status: int) -> None:
    recorded.add(URL, {"code": status}, status=status, headers={"retry-after": "120"})
    http = recorded.http()
    for _ in range(2):  # and a 429 here starts no back off
        response = http.send("POST", URL, TOKEN)
        assert response.status_code == status
        assert response.json() == {"code": status}
    assert response.headers["retry-after"] == "120"


def test_send_does_not_follow_a_redirect(recorded: Recorded) -> None:
    recorded.add(URL, status=307, headers={"location": OTHER})
    response = recorded.http().send("POST", URL, TOKEN)
    assert response.status_code == 307
    assert response.headers["location"] == OTHER
    assert recorded.urls == [URL]


def test_send_gives_the_decoded_body_without_the_headers_of_its_encoding(
    recorded: Recorded,
) -> None:
    packed = gzip.compress(b'{"ok": true}')
    recorded.add(
        URL,
        packed,
        headers={"content-encoding": "gzip", "content-type": "application/json", "x-kept": "yes"},
    )
    response = recorded.http().send("GET", URL, {})
    assert response.content == b'{"ok": true}'
    assert response.json() == {"ok": True}
    assert dict(response.headers) == {
        "content-type": "application/json",
        "x-kept": "yes",
        "content-length": "12",
    }


@pytest.mark.parametrize("url", ["http://api.example.com/thing", "ftp://api.example.com/thing"])
def test_send_must_be_https(recorded: Recorded, url: str) -> None:
    assert unavailable(recorded.http(), "send", url).reason == "not a plain https URL"
    assert recorded.requests == []


@pytest.mark.parametrize("method", ["get", "send"])
def test_nothing_is_asked_when_providers_are_turned_off(recorded: Recorded, method: str) -> None:
    transport = PublicOnlyTransport(recorded, recorded.resolve)
    http = ProviderHttp(transport, Limits(), "test", enabled=False)
    assert unavailable(http, method).reason == "providers are turned off"
    assert recorded.requests == []


def test_send_refuses_an_address_that_is_not_public_and_says_so(recorded: Recorded) -> None:
    recorded.addresses["api.example.com"] = ["127.0.0.1"]
    error = unavailable(recorded.http(), "send")
    assert error.reason == "address is not public"
    assert error.seconds == 60
    assert recorded.requests == []


def test_send_without_an_answer_keeps_nothing_of_the_error(recorded: Recorded) -> None:
    recorded.add(URL, httpx.ReadTimeout("while sending Authorization: Token made-up"))
    error = unavailable(recorded.http(), "send")
    assert error.reason == "ReadTimeout"
    assert str(error) == "ReadTimeout"
    assert error.seconds == 60
    assert error.__cause__ is None
    assert error.__context__ is None
    assert len(recorded.requests) == 1


def test_send_keeps_a_body_of_64_kib_and_leaves_out_a_larger_one(recorded: Recorded) -> None:
    recorded.add(URL, bytes(64 * 1024), status=201)
    recorded.add(OTHER, bytes(64 * 1024 + 1), status=201, headers={"x-kept": "yes"})
    http = recorded.http()
    assert len(http.send("POST", URL, TOKEN).content) == 64 * 1024
    response = http.send("POST", OTHER, TOKEN)
    assert response.content == b""
    assert response.status_code == 201
    assert response.headers["x-kept"] == "yes"


def test_send_leaves_out_a_body_that_breaks_off_and_closes_the_response() -> None:
    closed: list[bool] = []

    class Closing(BreaksOff):
        def close(self) -> None:
            closed.append(True)

    transport = Fixed(httpx.Response(202, headers={"x-kept": "yes"}, stream=Closing()))
    response = ProviderHttp(transport, Limits(), "test").send("POST", URL, TOKEN)
    assert response.content == b""
    assert response.status_code == 202
    assert response.headers["x-kept"] == "yes"
    assert closed == [True]


def test_send_leaves_out_a_body_that_arrives_too_slowly(
    recorded: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded.add(URL, b"late", status=201)
    http = recorded.http()
    monkeypatch.setattr(provider_http, "time", Ticking(1.0))
    assert http.send("POST", URL, TOKEN).content == b"late"
    monkeypatch.setattr(provider_http, "time", Ticking(61.0))
    response = http.send("POST", URL, TOKEN)
    assert response.content == b""
    assert response.status_code == 201


def test_send_waits_for_the_providers_interval(recorded: Recorded) -> None:
    clock = Clock()
    recorded.add(URL)
    http = recorded.http(min_interval=2, limits=clock.limits())
    http.send("POST", URL, TOKEN)
    http.send("POST", URL, TOKEN)
    assert clock.slept == [2]
    assert len(recorded.requests) == 2


def test_send_and_get_share_a_hosts_interval(recorded: Recorded) -> None:
    clock = Clock()
    limits = clock.limits()
    recorded.add(MUSICBRAINZ)
    recorded.http("a", limits=limits).get(MUSICBRAINZ)
    recorded.http("b", limits=limits).send("POST", MUSICBRAINZ, TOKEN)
    assert clock.slept == [1]


def test_send_is_refused_while_its_provider_or_host_backs_off(recorded: Recorded) -> None:
    clock = Clock()
    limits = clock.limits()
    recorded.add(URL, status=429, headers={"retry-after": "120"})
    recorded.add(OTHER, b"ok")
    assert unavailable(recorded.http("a", limits=limits), "get").seconds == 120
    for name, url in (("a", OTHER), ("b", URL)):
        error = unavailable(recorded.http(name, limits=limits), "send", url)
        assert error.reason == "backing off"
        assert error.seconds == 120
    assert recorded.urls == [URL]
    assert recorded.http("b", limits=limits).send("POST", OTHER, TOKEN).content == b"ok"


@pytest.mark.parametrize("method", ["get", "send"])
def test_other_logs_return_after_a_request_that_failed(
    caplog: pytest.LogCaptureFixture, method: str
) -> None:
    class Logging(Recorded):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            logging.getLogger("httpcore.http11").debug("request %s", request.url)
            return super().handle_request(request)

    fake = Logging()
    fake.add(URL + "?title=secret-song", httpx.ReadTimeout("no"))
    caplog.set_level(logging.DEBUG)
    with pytest.raises((httpx.ReadTimeout, Unavailable)):
        if method == "get":
            fake.http().get(URL + "?title=secret-song")
        else:
            fake.http().send("POST", URL + "?title=secret-song", TOKEN)
    assert len(fake.requests) == 1
    assert "secret-song" not in caplog.text
    logging.getLogger("httpcore.http11").debug("others log again")
    assert "others log again" in caplog.text


# get()


def test_get_returns_only_the_type_of_the_headers(recorded: Recorded) -> None:
    recorded.add(URL, {"a": 1}, headers={"set-cookie": "id=me", "x-other": "1"})
    response = recorded.http().get(URL)
    assert dict(response.headers) == {"content-type": "application/json", "content-length": "8"}
    assert str(response.url) == URL


@pytest.mark.parametrize("url", ["https://user:secret@api.example.com/x", "https:///thing"])
def test_first_url_must_name_a_host_and_no_user(recorded: Recorded, url: str) -> None:
    assert unavailable(recorded.http(), "get", url).reason == "not a plain https URL"
    assert recorded.requests == []


def test_get_drops_a_body_that_arrives_too_slowly(
    recorded: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    recorded.add(URL, b"late")
    http = recorded.http()
    monkeypatch.setattr(provider_http, "time", Ticking(1.0))
    assert http.get(URL).content == b"late"
    monkeypatch.setattr(provider_http, "time", Ticking(61.0))
    assert unavailable(http, "get").reason == "body too slow"


@pytest.mark.parametrize("status", [200, 302, 404, 429, 500])
def test_get_closes_the_response_whatever_comes_of_it(status: int) -> None:
    closed: list[bool] = []

    class Closing(httpx.ByteStream):
        def close(self) -> None:
            closed.append(True)

    http = ProviderHttp(Fixed(httpx.Response(status, stream=Closing(b"body"))), Limits(), "test")
    if status in (429, 500):
        assert unavailable(http, "get").reason == f"status {status}"
    else:
        assert http.get(URL).status_code == status
    assert closed == [True]


# PublicOnlyTransport


@pytest.mark.parametrize("problem", [socket.gaierror(-2, "unknown"), UnicodeError("too long")])
def test_a_name_that_does_not_resolve_is_a_failed_connection(
    recorded: Recorded, problem: Exception
) -> None:
    def resolve(host: str, port: int, **_: object) -> list[tuple[object, ...]]:
        assert (host, port) == ("api.example.com", 443)
        raise problem

    http = ProviderHttp(PublicOnlyTransport(recorded, resolve), Limits(), "test")
    with pytest.raises(httpx.ConnectError, match="cannot resolve the host") as error:
        http.get(URL)
    assert error.value.__cause__ is problem
    assert error.value.request.url == URL
    assert unavailable(http, "send").reason == "ConnectError"
    assert recorded.requests == []


def test_the_port_of_the_url_is_the_one_resolved(recorded: Recorded) -> None:
    ports: list[int] = []

    def resolve(host: str, port: int, **named: object) -> list[tuple[object, ...]]:
        ports.append(port)
        assert named == {"type": socket.SOCK_STREAM}
        return recorded.resolve(host, port)

    recorded.add("https://api.example.com:8443/thing", b"ok")
    http = ProviderHttp(PublicOnlyTransport(recorded, resolve), Limits(), "test")
    assert http.get("https://api.example.com:8443/thing").content == b"ok"
    assert ports == [8443]
    assert recorded.requests[0].url.port == 8443


def test_a_name_without_an_address_is_refused(recorded: Recorded) -> None:
    recorded.addresses["api.example.com"] = []
    assert unavailable(recorded.http(), "get").reason == "address is not public"
    assert recorded.requests == []


@pytest.mark.parametrize("problem", [httpx.ConnectError("no"), httpx.ConnectTimeout("no")])
def test_three_addresses_are_tried_and_the_last_failure_is_raised(
    recorded: Recorded, problem: Exception
) -> None:
    recorded.addresses["api.example.com"] = [PUBLIC_ADDRESS, *MORE_PUBLIC]
    recorded.add(URL, httpx.ConnectError("first"))
    recorded.add(URL, httpx.ConnectError("second"))
    recorded.add(URL, problem)
    with pytest.raises(type(problem)) as error:
        recorded.http().get(URL)
    assert error.value is problem
    assert [r.url.host for r in recorded.requests] == [PUBLIC_ADDRESS, *MORE_PUBLIC[:2]]


def test_the_next_address_is_tried_after_a_connection_that_timed_out(recorded: Recorded) -> None:
    recorded.addresses["api.example.com"] = [PUBLIC_ADDRESS, MORE_PUBLIC[0]]
    recorded.add(URL, httpx.ConnectTimeout("no"))
    recorded.add(URL, b"ok")
    assert recorded.http().get(URL).content == b"ok"
    assert [r.url.host for r in recorded.requests] == [PUBLIC_ADDRESS, MORE_PUBLIC[0]]


def test_fewer_addresses_are_each_tried_once(recorded: Recorded) -> None:
    recorded.addresses["api.example.com"] = [PUBLIC_ADDRESS, MORE_PUBLIC[0], PUBLIC_ADDRESS]
    recorded.add(URL, httpx.ConnectError("no"))
    with pytest.raises(httpx.ConnectError):
        recorded.http().get(URL)
    assert [r.url.host for r in recorded.requests] == [PUBLIC_ADDRESS, MORE_PUBLIC[0]]


def test_a_request_that_was_sent_is_not_sent_to_the_next_address(recorded: Recorded) -> None:
    recorded.addresses["api.example.com"] = [PUBLIC_ADDRESS, *MORE_PUBLIC]
    recorded.add(URL, httpx.ReadTimeout("no"))
    with pytest.raises(httpx.ReadTimeout):
        recorded.http().get(URL)
    assert len(recorded.requests) == 1


def test_closing_the_transport_closes_the_inner_one() -> None:
    inner = Fixed()
    PublicOnlyTransport(inner).close()
    assert inner.closed == 1


@pytest.mark.parametrize(
    "address",
    [
        PUBLIC_ADDRESS,
        *MORE_PUBLIC,
        "2001:4860:4860::8888",
        "2001:4860:4860::8888%eth0",
        "::ffff:8.8.8.8",
        "64:ff9b::808:808",
    ],
)
def test_addresses_on_the_public_internet(address: str) -> None:
    assert is_public(address)


# Limits


def test_the_boot_id_is_read_without_its_line_end(monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[str] = []

    class Proc:
        def __init__(self, path: str) -> None:
            asked.append(path)

        def read_text(self) -> str:
            return "0f0f0f0f-made-up\n"

    monkeypatch.setattr(provider_http, "Path", Proc)
    assert provider_http._boot_id() == "0f0f0f0f-made-up"
    assert asked == ["/proc/sys/kernel/random/boot_id"]


@pytest.mark.parametrize("problem", [FileNotFoundError(), PermissionError()])
def test_a_machine_without_a_boot_id_has_an_empty_one(
    monkeypatch: pytest.MonkeyPatch, problem: OSError
) -> None:
    class Proc:
        def __init__(self, path: str) -> None:
            pass

        def read_text(self) -> str:
            raise problem

    monkeypatch.setattr(provider_http, "Path", Proc)
    assert provider_http._boot_id() == ""


def test_a_shorter_back_off_does_not_end_a_longer_one() -> None:
    clock = Clock()
    limits = clock.limits()
    limits.block(["a", "b"], 100)
    limits.block(["a"], 10)
    limits.block(["b"], 200)
    for key, seconds in (("a", 100), ("b", 200)):
        with pytest.raises(Unavailable) as error:
            limits.wait({key: 0.0})
        assert (error.value.reason, error.value.seconds) == ("backing off", seconds)
    limits.wait({"c": 0.0})
    assert clock.slept == []


def test_a_key_that_is_only_checked_refuses_but_takes_no_slot() -> None:
    clock = Clock()
    limits = clock.limits()
    limits.wait({"host": 5.0}, also=("provider",))
    limits.wait({"provider": 5.0})  # its slot was not taken
    assert clock.slept == []
    limits.block(["provider"], 30)
    with pytest.raises(Unavailable) as error:
        limits.wait({"other": 0.0}, also=("provider",))
    assert (error.value.reason, error.value.seconds) == ("backing off", 30)


def test_the_check_runs_before_each_try_and_may_give_up() -> None:
    clock = Clock()
    limits = clock.limits()
    calls: list[float] = []
    limits.wait({"k": 2.0}, check=lambda: calls.append(clock.time))
    assert calls == [1000.0]
    limits.wait({"k": 2.0}, patient=True, check=lambda: calls.append(clock.time))
    assert calls == [1000.0, 1000.0, 1002.0]
    assert clock.slept == [2.0]

    class GaveUp(Exception):
        pass

    def give_up() -> None:
        raise GaveUp

    clock.time += 10
    with pytest.raises(GaveUp):
        limits.wait({"free": 5.0}, check=give_up)
    limits.wait({"free": 5.0})  # the one that gave up took no slot
    assert clock.slept == [2.0]


def test_a_wait_of_five_seconds_is_waited_and_a_longer_one_takes_no_slot() -> None:
    clock = Clock()
    limits = clock.limits()
    limits.wait({"edge": 5.0})
    limits.wait({"edge": 5.0})
    assert clock.slept == [5.0]

    limits.wait({"k": 6.0})
    with pytest.raises(Unavailable) as error:
        limits.wait({"k": 6.0, "free": 9.0})
    assert (error.value.reason, error.value.seconds) == ("rate limit", 6.0)
    clock.time += 6
    limits.wait({"k": 6.0, "free": 9.0})  # the refused one took neither slot
    assert clock.slept == [5.0]


def test_a_patient_wait_goes_on_for_a_minute_and_no_longer() -> None:
    clock = Clock()
    limits = clock.limits()
    limits.wait({"k": 60.0})
    limits.wait({"k": 60.0}, patient=True)
    assert clock.slept == [60.0]
    limits.wait({"long": 61.0})
    with pytest.raises(Unavailable) as error:
        limits.wait({"long": 61.0}, patient=True)
    assert (error.value.reason, error.value.seconds) == ("rate limit", 61.0)
    assert clock.slept == [60.0]
