"""The only way a provider reaches the network.

It keeps to the rate limits and Retry-After, follows redirects only over HTTPS, and
never connects to an address that is not on the public internet. It blocks while it
waits, so it must not be called from an `async def` function.
"""

import ipaddress
import logging
import socket
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from email.utils import parsedate_to_datetime
from typing import Any

import httpx

from fig import __version__

USER_AGENT = f"fig/{__version__} (https://github.com/SDNick484/fig)"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_BODY = 10 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_SECONDS = 60.0  # for one response body, however slowly it arrives
MAX_WAIT = 5.0  # for a rate limit slot
RETRY_SECONDS = 60.0
MAX_RETRY_SECONDS = 24 * 3600.0
# Seconds between requests to a host, whichever provider asks.
HOST_INTERVALS: dict[str, float] = {"musicbrainz.org": 1.0}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")

Resolve = Callable[..., list[tuple[Any, ...]]]


class Unavailable(Exception):
    """No answer now. Ask again after `seconds`."""

    def __init__(self, reason: str, seconds: float = RETRY_SECONDS) -> None:
        super().__init__(reason)
        self.reason = reason
        self.seconds = seconds


# httpcore logs requests at DEBUG, and a provider's URL names the track.
_quiet = threading.local()


def _not_from_providers(record: logging.LogRecord) -> bool:
    return not getattr(_quiet, "on", False)


for _name in ("httpcore.connection", "httpcore.http11", "httpcore.http2"):
    logging.getLogger(_name).addFilter(_not_from_providers)


class Limits:
    """When each provider and each host may next be asked. Safe between threads."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._lock = threading.Lock()
        self._next: dict[str, float] = {}
        self._blocked: dict[str, float] = {}

    def _check_blocked(self, keys: Iterable[str], now: float) -> None:
        remaining = max((self._blocked.get(key, now) - now for key in keys), default=0)
        if remaining > 0:
            raise Unavailable("backing off", remaining)

    def wait(self, intervals: Mapping[str, float], also: Iterable[str] = ()) -> None:
        """Take the next slot that is free for every key, and sleep until it.

        A key in `also` is refused while it backs off, but no slot of it is taken.
        """
        keys = (*intervals, *also)
        with self._lock:
            now = self._clock()
            self._check_blocked(keys, now)
            start = max([now, *(self._next.get(key, now) for key in intervals)])
            if start - now > MAX_WAIT:
                raise Unavailable("rate limit", start - now)
            for key, interval in intervals.items():
                self._next[key] = start + interval
        if start > now:
            self._sleep(start - now)
            with self._lock:  # a 429 may have arrived in the meantime
                self._check_blocked(keys, self._clock())

    def block(self, keys: Iterable[str], seconds: float) -> None:
        with self._lock:
            until = self._clock() + seconds
            for key in keys:
                self._blocked[key] = max(until, self._blocked.get(key, until))


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return ip.is_global and not ip.is_multicast


class PublicOnlyTransport(httpx.BaseTransport):
    """Resolve the host, refuse it unless every address is public, and connect to one.

    Connecting to the checked address, not the name, means that a second DNS answer
    cannot point the request somewhere else. TLS still verifies the name. The inner
    transport must not reuse connections, which would be matched by address.
    """

    def __init__(self, inner: httpx.BaseTransport, resolve: Resolve = socket.getaddrinfo) -> None:
        self._inner = inner
        self._resolve = resolve

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        host = request.url.raw_host.decode("ascii")
        try:
            found = self._resolve(host, request.url.port or 443, type=socket.SOCK_STREAM)
        except (OSError, UnicodeError) as error:
            raise httpx.ConnectError("cannot resolve the host", request=request) from error
        addresses = list(dict.fromkeys(str(info[4][0]) for info in found))
        if not addresses or not all(map(is_public, addresses)):
            raise Unavailable("address is not public")
        for number, address in enumerate(addresses[:3], start=1):
            pinned = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                headers=request.headers,
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": host},
            )
            try:
                return self._inner.handle_request(pinned)
            except (httpx.ConnectError, httpx.ConnectTimeout):
                if number == min(len(addresses), 3):
                    raise
        raise AssertionError("unreachable")

    def close(self) -> None:
        self._inner.close()


def network_transport() -> httpx.BaseTransport:
    return httpx.HTTPTransport(limits=httpx.Limits(max_keepalive_connections=0))


def _retry_after(value: str | None, now: float) -> float:
    """Retry-After, given in seconds or as a date."""
    if value is None:
        return RETRY_SECONDS
    value = value.strip()
    if value.isascii() and value.isdigit():
        seconds = float(value)
    else:
        try:
            seconds = parsedate_to_datetime(value).timestamp() - now
        except (ValueError, TypeError, OverflowError):
            return RETRY_SECONDS
    return min(max(seconds, 0.0), MAX_RETRY_SECONDS)


class ProviderHttp:
    """Requests on behalf of one provider."""

    def __init__(
        self,
        transport: httpx.BaseTransport,
        limits: Limits,
        name: str,
        min_interval: float = 0.0,
        enabled: bool = True,
        now: Callable[[], float] = time.time,
    ) -> None:
        self._transport = transport
        self._limits = limits
        self._key = f"provider:{name}"
        self._min_interval = min_interval
        self._enabled = enabled
        self._now = now

    def get(self, url: str, params: Mapping[str, str | int] | None = None) -> httpx.Response:
        """GET a public HTTPS URL and return the response with its whole body.

        No cookie, credential, or header of the caller's goes with it.
        """
        if not self._enabled:
            raise Unavailable("providers are turned off")
        target = httpx.URL(url)
        if params is not None:
            target = target.copy_merge_params(dict(params))
        _quiet.on = True
        try:
            for hop in range(MAX_REDIRECTS + 1):
                response = self._one(target, first=hop == 0)
                if not response.has_redirect_location:
                    return response
                target = target.join(response.headers["location"])
            raise Unavailable("too many redirects")
        finally:
            _quiet.on = False

    def _one(self, url: httpx.URL, first: bool) -> httpx.Response:
        if url.scheme != "https" or not url.host or url.userinfo:
            raise Unavailable("not a plain https URL")
        host = f"host:{url.host}"
        intervals = {host: HOST_INTERVALS.get(url.host, 0.0)}
        if first:
            intervals[self._key] = self._min_interval
        # A redirect is part of the same request, so the provider's interval passed.
        self._limits.wait(intervals, also=(self._key,))
        # A request built here has no cookie jar and none of a client's headers.
        request = httpx.Request(
            "GET",
            url,
            headers={"User-Agent": USER_AGENT},
            extensions={"timeout": TIMEOUT.as_dict()},
        )
        response = self._transport.handle_request(request)
        try:
            status = response.status_code
            if status in (429, 503):
                seconds = _retry_after(response.headers.get("retry-after"), self._now())
                self._limits.block((self._key, host), seconds)
                raise Unavailable(f"status {status}", seconds)
            if status >= 500 or status in (401, 403, 408, 425):
                raise Unavailable(f"status {status}")
            kept = {
                name: response.headers[name]
                for name in ("content-type", "location")
                if name in response.headers
            }
            if 300 <= status < 400:
                return httpx.Response(status, headers=kept, request=request)
            body = bytearray()
            deadline = time.monotonic() + MAX_SECONDS
            response.request = request
            for chunk in response.iter_bytes(64 * 1024):
                body += chunk
                if len(body) > MAX_BODY:
                    raise Unavailable("body too large")
                if time.monotonic() > deadline:
                    raise Unavailable("body too slow")
            return httpx.Response(status, headers=kept, content=bytes(body), request=request)
        finally:
            response.close()
