import ipaddress
import itertools
import logging
from email.utils import formatdate

import httpx
import pytest

from fig import __version__
from fig.providers import http as provider_http
from fig.providers.http import Limits, Unavailable, is_public
from tests.providers.fake import PUBLIC_ADDRESS, Recorded

URL = "https://api.example.com/thing"
OTHER = "https://other.example.com/thing"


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


def refused(recorded: Recorded, url: str = URL) -> Unavailable:
    with pytest.raises(Unavailable) as error:
        recorded.http().get(url)
    return error.value


def test_only_the_user_agent_identifies_and_no_cookie_returns(recorded: Recorded) -> None:
    recorded.add(URL, {"a": 1}, headers={"set-cookie": "id=me"})
    http = recorded.http()
    assert http.get(URL).json() == {"a": 1}
    assert http.get(URL).status_code == 200
    for request in recorded.requests:
        assert dict(request.headers) == {
            "host": "api.example.com",
            "user-agent": f"fig/{__version__} (https://github.com/SDNick484/fig)",
        }


def test_timeouts_and_the_checked_address(recorded: Recorded) -> None:
    recorded.add(URL + "?q=a+b&n=2")
    recorded.http().get(URL, {"q": "a b", "n": 2})
    request = recorded.requests[0]
    assert request.extensions["timeout"]["connect"] == 5.0
    assert request.extensions["timeout"]["read"] == 10.0
    assert request.url.host == PUBLIC_ADDRESS
    assert request.extensions["sni_hostname"] == "api.example.com"


def test_the_next_address_is_tried_after_a_failed_connection(recorded: Recorded) -> None:
    recorded.addresses["api.example.com"] = [PUBLIC_ADDRESS, "8.8.8.8"]
    recorded.add(URL, httpx.ConnectError("no"))
    recorded.add(URL, b"ok")
    assert recorded.http().get(URL).content == b"ok"
    assert [r.url.host for r in recorded.requests] == [PUBLIC_ADDRESS, "8.8.8.8"]


@pytest.mark.parametrize("status", [200, 404])
def test_answers_the_provider_judges(recorded: Recorded, status: int) -> None:
    recorded.add(URL, status=status)
    assert recorded.http().get(URL).status_code == status


@pytest.mark.parametrize("status", [401, 403, 408, 425, 500, 502, 504])
def test_statuses_that_mean_later(recorded: Recorded, status: int) -> None:
    recorded.add(URL, status=status)
    assert refused(recorded).seconds == 60


@pytest.mark.parametrize("status", [429, 503])
@pytest.mark.parametrize(
    ("header", "seconds"),
    [
        ("120", 120),
        (formatdate(5000 + 90, usegmt=True), 90),
        (None, 60),
        ("soon", 60),
        ("999999999", 86400),
    ],
)
def test_back_off_for_provider_and_host(
    recorded: Recorded, status: int, header: str | None, seconds: float
) -> None:
    clock = Clock()
    limits = clock.limits()
    headers = {} if header is None else {"retry-after": header}
    recorded.add(URL, status=status, headers=headers)
    recorded.add(URL, b"ok")
    recorded.add(OTHER, b"ok")

    def get(name: str, url: str) -> httpx.Response:
        transport = provider_http.PublicOnlyTransport(recorded, recorded.resolve)
        return provider_http.ProviderHttp(transport, limits, name, now=lambda: 5000.0).get(url)

    with pytest.raises(Unavailable) as error:
        get("a", URL)
    assert error.value.seconds == seconds
    clock.time += seconds - 1
    for name, url in (("a", URL), ("a", OTHER), ("b", URL)):
        with pytest.raises(Unavailable) as error:
            get(name, url)
        assert error.value.seconds == pytest.approx(1)
    assert len(recorded.requests) == 1
    assert get("b", OTHER).content == b"ok"  # neither the provider nor the host
    clock.time += 1
    assert get("a", URL).content == b"ok"


def test_provider_interval_waits_and_gives_up_past_five_seconds(recorded: Recorded) -> None:
    clock = Clock()
    limits = clock.limits()
    recorded.add(URL)
    http = recorded.http(min_interval=2, limits=limits)
    http.get(URL)
    http.get(URL)
    assert clock.slept == [2]
    slow = recorded.http("slow", min_interval=30, limits=limits)
    slow.get(URL)
    with pytest.raises(Unavailable) as error:
        slow.get(URL)
    assert error.value.seconds == 30
    assert len(recorded.requests) == 3


def test_musicbrainz_is_asked_once_a_second_by_everyone(recorded: Recorded) -> None:
    clock = Clock()
    limits = clock.limits()
    url = "https://musicbrainz.org/ws/2/release-group"
    recorded.add(url)
    recorded.http("a", limits=limits).get(url)
    recorded.http("b", limits=limits).get(url)
    assert clock.slept == [1]


def test_redirects_are_followed_five_times(recorded: Recorded) -> None:
    hops = [f"https://h{n}.example.com/x" for n in range(6)]
    for here, there in itertools.pairwise(hops):
        recorded.add(here, status=307, headers={"location": there})
    recorded.add(hops[5], b"end")
    response = recorded.http().get(hops[0])
    assert response.content == b"end"
    assert str(response.url) == hops[5]

    recorded.add(URL, status=302, headers={"location": hops[0]})
    assert refused(recorded).reason == "too many redirects"


def test_a_redirect_does_not_wait_for_the_provider_interval(recorded: Recorded) -> None:
    clock = Clock()
    recorded.add(URL, status=302, headers={"location": OTHER})
    recorded.add(OTHER, b"there")
    http = recorded.http(min_interval=30, limits=clock.limits())
    assert http.get(URL).content == b"there"
    assert clock.slept == []


def test_a_relative_redirect_keeps_the_host(recorded: Recorded) -> None:
    recorded.add(URL, status=301, headers={"location": "/moved"})
    recorded.add("https://api.example.com/moved", b"here")
    assert recorded.http().get(URL).content == b"here"


@pytest.mark.parametrize(
    "location",
    [
        "http://api.example.com/plain",
        "ftp://api.example.com/file",
        "https://user:secret@api.example.com/x",
    ],
)
def test_redirect_must_be_plain_https(recorded: Recorded, location: str) -> None:
    recorded.add(URL, status=302, headers={"location": location})
    refused(recorded)
    assert len(recorded.requests) == 1


def test_first_url_must_be_https(recorded: Recorded) -> None:
    refused(recorded, "http://api.example.com/thing")
    assert recorded.requests == []


# The RFC 1918 addresses are built from numbers, so that the privacy check passes.
NOT_PUBLIC = [
    "127.0.0.1",
    "0.0.0.0",
    "169.254.169.254",
    "100.64.0.1",
    "224.0.0.1",
    str(ipaddress.IPv4Address(10 << 24 | 1)),
    str(ipaddress.IPv4Address(172 << 24 | 16 << 16 | 1)),
    str(ipaddress.IPv4Address(192 << 24 | 168 << 16 | 1)),
    "::1",
    "fe80::1%eth0",
    "fd00::1",
    "::ffff:127.0.0.1",
    "::127.0.0.1",
    "::ffff:0:7f00:1",
    "fec0::1",
    "64:ff9b::7f00:1",
]


@pytest.mark.parametrize("address", NOT_PUBLIC)
def test_redirect_to_a_name_that_is_not_public(recorded: Recorded, address: str) -> None:
    assert not is_public(address)
    recorded.addresses["inside.example.com"] = [PUBLIC_ADDRESS, address]
    recorded.add(URL, status=302, headers={"location": "https://inside.example.com/admin"})
    assert refused(recorded).reason == "address is not public"
    assert recorded.urls == [URL]


@pytest.mark.parametrize("host", ["127.0.0.1", "[::1]", "169.254.169.254"])
def test_redirect_to_an_address_that_is_not_public(recorded: Recorded, host: str) -> None:
    recorded.add(URL, status=302, headers={"location": f"https://{host}/admin"})
    assert refused(recorded).reason == "address is not public"
    assert len(recorded.requests) == 1


def test_the_real_resolver_refuses_localhost(recorded: Recorded) -> None:
    transport = provider_http.PublicOnlyTransport(recorded)
    with pytest.raises(Unavailable):
        provider_http.ProviderHttp(transport, Limits(), "a").get("https://localhost/")
    assert recorded.requests == []


def test_body_over_ten_megabytes_is_dropped(recorded: Recorded) -> None:
    recorded.add(URL, bytes(10 * 1024 * 1024))
    recorded.add(OTHER, bytes(10 * 1024 * 1024 + 1))
    assert len(recorded.http().get(URL).content) == 10 * 1024 * 1024
    assert refused(recorded, OTHER).reason == "body too large"


def test_request_logs_do_not_name_the_track(
    recorded: Recorded, caplog: pytest.LogCaptureFixture
) -> None:
    class Logging(Recorded):
        def handle_request(self, request: httpx.Request) -> httpx.Response:
            logging.getLogger("httpcore.http11").debug("request %s", request.url)
            return super().handle_request(request)

    fake = Logging()
    fake.add(URL + "?title=secret-song")
    caplog.set_level(logging.DEBUG)
    fake.http().get(URL, {"title": "secret-song"})
    assert "secret-song" not in caplog.text
    logging.getLogger("httpcore.http11").debug("others still log")
    assert "others still log" in caplog.text
