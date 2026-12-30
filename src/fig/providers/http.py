"""The only way a provider reaches the network.

It keeps to the rate limits and Retry-After, follows redirects only over HTTPS, and
never connects to an address that is not on the public internet. It blocks while it
waits, so it must not be called from an `async def` function.
"""

import ipaddress
import json
import logging
import os
import socket
import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any

import httpx

from fig import __version__
from fig.locks import exclusive

USER_AGENT = f"fig/{__version__} (https://github.com/SDNick484/fig)"
TIMEOUT = httpx.Timeout(10.0, connect=5.0)
MAX_BODY = 10 * 1024 * 1024
MAX_REDIRECTS = 5
MAX_SECONDS = 60.0  # for one response body, however slowly it arrives
MAX_WAIT = 5.0  # for a rate limit slot
PATIENT_WAIT = 60.0  # the same, for work that lets others go first
RETRY_SECONDS = 60.0
MAX_RETRY_SECONDS = 24 * 3600.0
# Seconds between requests to a host, whichever provider asks.
HOST_INTERVALS: dict[str, float] = {
    "musicbrainz.org": 1.0,
    "api.listenbrainz.org": 1.0,
    "labs.api.listenbrainz.org": 1.0,
}
# The same, for all the hosts under a domain together. Radio Browser's servers are mirrors.
DOMAIN_INTERVALS: dict[str, float] = {"api.radio-browser.info": 1.0}
_NAT64 = ipaddress.ip_network("64:ff9b::/96")
_IPV6 = ipaddress.IPv6Network("2000::/3")  # all that is given out for the public internet

_NAMES = ("next", "blocked")  # the fields of _Times

Resolve = Callable[..., list[tuple[Any, ...]]]

log = logging.getLogger(__name__)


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


@dataclass
class _Times:
    """By key, on the clock of the Limits."""

    next: dict[str, float] = field(default_factory=dict)  # the first slot not taken
    blocked: dict[str, float] = field(default_factory=dict)  # backing off until then

    def forget_past(self, now: float) -> None:
        for times in (self.next, self.blocked):
            for key in [key for key, at in times.items() if at <= now]:
                del times[key]


def _boot_id() -> str:
    """Changes when the machine starts, as the zero of time.monotonic() does."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()
    except OSError:
        return ""


class Limits:
    """When each provider and each host may next be asked. Safe between threads.

    With a `file`, they are kept in it, and hold for every process that uses the same
    one. Every such process must have the same clock. The default is one for the whole
    machine, is not changed by setting the time, and starts anew at a boot. So what the
    file says from before a boot is ignored.
    """

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        file: Path | None = None,
    ) -> None:
        self._clock = clock
        self._sleep = sleep
        self._file = file
        self._lock = threading.Lock()
        self._memory = _Times()  # without a file

    @contextmanager
    def _times(self) -> Iterator[_Times]:
        """The times, to read and change while nobody else does.

        The block must be short. If it raises, the changes to a file are dropped.
        """
        if self._file is None:
            with self._lock:
                yield self._memory
            return
        try:
            with exclusive(self._file.with_suffix(".lock"), MAX_WAIT):
                times = self._load(self._file)
                yield times
                self._save(self._file, times)
        except OSError as error:
            # Without a record of it, no request may be made.
            raise Unavailable(f"rate limits: {type(error).__name__}") from error

    def _load(self, file: Path) -> _Times:
        now = self._clock()
        try:
            data = json.loads(file.read_bytes())
            # The time it was written tells a boot apart where there is no boot ID.
            if data["boot"] != _boot_id() or data["at"] > now:
                return _Times()
            return _Times(
                *({str(key): float(at) for key, at in data[name].items()} for name in _NAMES)
            )
        except FileNotFoundError:
            return _Times()
        except (ValueError, TypeError, KeyError, AttributeError):
            # A process that is killed does not leave this, but a power cut may.
            log.warning("the rate limits' file was damaged, and starts anew")
            return _Times()

    def _save(self, file: Path, times: _Times) -> None:
        """All or nothing. A temporary file that a killed process left is used again."""
        now = self._clock()
        times.forget_past(now)
        data = {"boot": _boot_id(), "at": now} | {name: getattr(times, name) for name in _NAMES}
        temporary = file.with_suffix(".tmp")
        temporary.write_text(json.dumps(data))
        os.replace(temporary, file)

    @staticmethod
    def _check_blocked(times: _Times, keys: Iterable[str], now: float) -> None:
        remaining = max((times.blocked.get(key, now) - now for key in keys), default=0)
        if remaining > 0:
            raise Unavailable("backing off", remaining)

    def wait(
        self,
        intervals: Mapping[str, float],
        also: Iterable[str] = (),
        patient: bool = False,
        check: Callable[[], None] | None = None,
    ) -> None:
        """Take the next slot that is free for every key, and sleep until it.

        A key in `also` is refused while it backs off, but no slot of it is taken.

        A patient caller lets others go first: it takes no slot ahead of its time, only
        one that is free when it is due. Others take theirs at once, so while one of them
        waits, there is none. It waits for up to PATIENT_WAIT instead of MAX_WAIT.

        `check` runs before each try to take a slot, for a patient caller about once a
        second, and may raise to give up. No lock is held then.
        """
        keys = (*intervals, *also)
        give_up = self._clock() + (PATIENT_WAIT if patient else MAX_WAIT)
        while True:
            if check is not None:
                check()
            with self._times() as times:
                now = self._clock()
                self._check_blocked(times, keys, now)
                start = max([now, *(times.next.get(key, now) for key in intervals)])
                if start > max(now, give_up):
                    raise Unavailable("rate limit", start - now)
                if start == now or not patient:
                    for key, interval in intervals.items():
                        times.next[key] = start + interval
            if start == now:
                return
            self._sleep(start - now)
            if not patient:
                break
        with self._times() as times:  # a 429 may have arrived in the meantime
            self._check_blocked(times, keys, self._clock())

    def block(self, keys: Iterable[str], seconds: float) -> None:
        with self._times() as times:
            until = self._clock() + seconds
            for key in keys:
                times.blocked[key] = max(until, times.blocked.get(key, until))


def is_public(address: str) -> bool:
    ip = ipaddress.ip_address(address.partition("%")[0])
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            ip = ip.ipv4_mapped
        elif ip in _NAT64:
            ip = ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
        elif ip not in _IPV6:
            # Python calls some old forms global, and those may hold a private IPv4 address.
            return False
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
        patient: bool = False,
        check: Callable[[], None] | None = None,
    ) -> None:
        self._transport = transport
        self._limits = limits
        self._key = f"provider:{name}"
        self._min_interval = min_interval
        self._enabled = enabled
        self._now = now
        self._patient = patient
        self._check = check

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
        for domain, seconds in DOMAIN_INTERVALS.items():
            if url.host.endswith(f".{domain}"):
                intervals[f"domain:{domain}"] = seconds
        if first:
            intervals[self._key] = self._min_interval
        # A redirect is part of the same request, so the provider's interval passed.
        self._limits.wait(intervals, also=(self._key,), patient=self._patient, check=self._check)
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

    def send(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str],
        content: bytes = b"",
        timeout: httpx.Timeout = TIMEOUT,
    ) -> httpx.Response:
        """One request that may carry a credential. Returns the answer, whatever its status.

        A redirect is not followed, so nothing goes to another host. Without an answer it
        raises Unavailable, which holds nothing of the original error: its text may quote a
        header. A body that breaks off, or is large, is left out, and the status stands.
        """
        if not self._enabled:
            raise Unavailable("providers are turned off")
        target = httpx.URL(url)
        if target.scheme != "https":
            raise Unavailable("not a plain https URL")
        host = f"host:{target.host}"
        self._limits.wait(
            {host: HOST_INTERVALS.get(target.host, 0.0), self._key: self._min_interval}
        )
        _quiet.on = True
        try:
            request = httpx.Request(
                method,
                target,
                headers={"User-Agent": USER_AGENT, **headers},
                content=content,
                extensions={"timeout": timeout.as_dict()},
            )
            response = self._transport.handle_request(request)
            response.request = request
            try:
                body = _small_body(response)
            finally:
                response.close()
            # The body is decoded, so its encoding and length are no longer true.
            kept = [
                (name, value)
                for name, value in response.headers.items()
                if name not in ("content-encoding", "content-length", "transfer-encoding")
            ]
            return httpx.Response(response.status_code, headers=kept, content=body)
        except Unavailable:
            raise
        except Exception as error:
            problem = type(error).__name__
        finally:
            _quiet.on = False
        raise Unavailable(problem)  # out here, so that it does not refer to the error


def _small_body(response: httpx.Response) -> bytes:
    """The body, or nothing if it breaks off, is too slow, or is over 64 KiB."""
    body = bytearray()
    deadline = time.monotonic() + MAX_SECONDS
    try:
        for chunk in response.iter_bytes():
            body += chunk
            if len(body) > 64 * 1024 or time.monotonic() > deadline:
                return b""
    except httpx.HTTPError:
        return b""
    return bytes(body)
