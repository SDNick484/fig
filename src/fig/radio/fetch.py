"""The only way fig reaches a radio station.

People type these addresses, and the server fetches them. So this is the wall between
them and the other devices in the house: every connection, also after a redirect or a
playlist file, goes to an address that was checked to be on the public internet. No
setting turns the check off.

Nothing here says what it fetched, neither in a log nor in the text of an error.
"""

import asyncio
import errno
import functools
import ipaddress
import logging
import re
import socket
import ssl
import threading
import unicodedata
from collections.abc import AsyncIterator, Awaitable, Callable, Iterable, Iterator
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from dataclasses import dataclass
from types import TracebackType
from typing import Literal, Self

import h11
import httpx

from fig.providers.http import USER_AGENT, is_public
from fig.radio import playlist_file

OPEN_SECONDS = 10.0  # from the lookup to the first sound, with redirects and playlist files
CONNECT_SECONDS = 3.0  # for one of a name's addresses
LINE_SECONDS = 3.0  # for a line of a playlist file, while there are others
IDLE_SECONDS = 20.0  # without a byte, once it is open
MAX_ADDRESS = 2000
MAX_HEAD = 16 * 1024
MAX_START = 64 * 1024  # of a playlist file, or to find sound in
MAX_REDIRECTS = 3
MAX_FILES = 2  # a playlist file, and one that it names
MAX_LINES = 20  # of a playlist file, as each may need a lookup
MAX_ADDRESSES = 3  # of one name
MAX_LOOKUPS = 8  # at a time, as one that hangs cannot be stopped
MAX_OPENINGS = 16  # at a time, as each may hold some 300 KB
MAX_NAME = 255
_READ = 16 * 1024

Reason = Literal["not_allowed", "no_answer", "not_a_stream", "hls"]
Kind = Literal["mp3", "aac", "other"]
Resolve = Callable[[str, int], Iterable[str]]
Connect = Callable[[str, int], Awaitable[socket.socket]]

# The types that may be sound. Stations often name the wrong one, so the bytes decide which.
_SOUND_TYPES = frozenset(
    {
        "",  # none was sent
        "application/octet-stream",
        "audio/mpeg",
        "audio/mp3",
        "audio/mpeg3",
        "audio/x-mpeg",
        "audio/x-mp3",
        "audio/aac",
        "audio/aacp",
        "audio/x-aac",
        "audio/x-aacp",
        "application/ogg",
        "application/x-ogg",
        "audio/ogg",
        "audio/x-ogg",
        "audio/opus",
        "audio/vorbis",
    }
)
_LABEL = re.compile(r"[a-z0-9_-]{1,63}")
_STATUS = re.compile(rb"(?:HTTP/(1\.[01])|ICY) ([0-9]{3})(?![0-9])")
_HEAD_END = re.compile(rb"\n\r?\n")


class Refused(Exception):
    """The address cannot be played. The text is the reason, and holds nothing of the address."""

    def __init__(self, reason: Reason) -> None:
        super().__init__(reason)
        self.reason: Reason = reason


# In debug mode, asyncio logs whom it connects to. A callback inherits the value from the
# code that scheduled it, so this covers what a connection does later, too. It does not cover
# what the loop itself says about a slow callback: its function, with the arguments. So no
# callback here is given an address, and no future holds one or an error that names one.
_quiet: ContextVar[bool] = ContextVar("radio_quiet", default=False)


def _not_from_radio(_record: logging.LogRecord) -> bool:
    return not _quiet.get()


logging.getLogger("asyncio").addFilter(_not_from_radio)


@contextmanager
def _quietly() -> Iterator[None]:
    token = _quiet.set(True)
    try:
        yield
    finally:
        _quiet.reset(token)


def look_up(name: str, port: int, flags: int = 0) -> list[str]:
    found = socket.getaddrinfo(name, port, type=socket.SOCK_STREAM, flags=flags)
    return [str(info[4][0]) for info in found]


def _settle(future: asyncio.Future[None]) -> None:
    if not future.done():
        future.set_result(None)


async def connect_to(address: str, port: int) -> socket.socket:
    # Not the loop's sock_connect(), which gives the address to a callback.
    loop = asyncio.get_running_loop()
    sock = socket.socket(socket.AF_INET6 if ":" in address else socket.AF_INET)
    try:
        sock.setblocking(False)
        problem = sock.connect_ex((address, port))
        if problem in (errno.EINPROGRESS, errno.EINTR):
            writable: asyncio.Future[None] = loop.create_future()
            loop.add_writer(sock, _settle, writable)
            try:
                await writable
            finally:
                loop.remove_writer(sock)
            problem = sock.getsockopt(socket.SOL_SOCKET, socket.SO_ERROR)
        if problem:
            raise OSError(problem, "cannot connect")
    except BaseException:
        sock.close()
        raise
    return sock


@functools.cache
def tls_context() -> ssl.SSLContext:
    return httpx.create_ssl_context(trust_env=False)


def _parse(address: str) -> httpx.URL:
    """An address that may be looked up, with its host in lower case and ASCII."""
    address = address.strip()
    if len(address) > MAX_ADDRESS:
        raise Refused("not_allowed")
    try:
        url = httpx.URL(address)
        host = url.raw_host.decode("ascii")
        if host.endswith("."):
            # It means the same, but a certificate never has the dot.
            host = host[:-1]
            url = url.copy_with(host=host)
        url = url.copy_with(fragment=None)
    except (httpx.InvalidURL, ValueError):
        raise Refused("not_allowed") from None
    if ":" in host:
        named = "%" not in host  # a zone is one of this machine's own networks
    else:
        named = len(host) <= 253 and all(map(_LABEL.fullmatch, host.split(".")))
    if (
        url.scheme not in ("http", "https")
        or not named
        or url.userinfo
        or not 0 < _port(url) < 65536
        or len(str(url)) > MAX_ADDRESS
    ):
        raise Refused("not_allowed")
    return url


def normal(address: str) -> str | None:
    """The address as it would be stored, or None if it is refused without a lookup."""
    try:
        return str(_parse(address))
    except Refused:
        return None


def _port(url: httpx.URL) -> int:
    if url.port is not None:
        return url.port
    return 443 if url.scheme == "https" else 80


def _join(url: httpx.URL, location: bytes) -> httpx.URL:
    try:
        return _parse(str(url.join(_decode(location))))
    except (httpx.InvalidURL, ValueError):
        raise Refused("not_allowed") from None


def _decode(value: bytes) -> str:
    try:
        return value.decode("utf-8")
    except UnicodeDecodeError:
        return value.decode("cp1252", "replace")


# They turn the direction of the text around, also of what stands after the name. The other
# characters of their category (Cf) stay, as some scripts need them to join letters.
_BIDIRECTIONAL = frozenset(
    "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069"
)


def clean_name(value: bytes) -> str:
    """A name as a station sends it: UTF-8, else Windows-1252, without control characters."""
    kept = (
        c
        for c in _decode(value)
        if c not in _BIDIRECTIONAL and unicodedata.category(c) not in ("Cc", "Zl", "Zp")
    )
    return "".join(kept).strip()[:MAX_NAME].strip()


# A frame's length, and what every frame of the same stream has in common
_Frame = tuple[int, int]
_FRAME_HEAD = 7
_KBPS_1 = (0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320)
_KBPS_2 = (0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160)


def _mp3_frame(head: bytes) -> _Frame | None:
    """MPEG 1, 2, or 2.5, layer 3."""
    word = int.from_bytes(head[:4])
    version, layer = word >> 19 & 3, word >> 17 & 3
    rate, hertz = word >> 12 & 15, word >> 10 & 3
    if word >> 21 != 0x7FF or version == 1 or layer != 1 or rate in (0, 15) or hertz == 3:
        return None
    first = version == 3
    samples = (44100, 48000, 32000)[hertz] >> (0 if first else 1 if version == 2 else 2)
    bits = (144 if first else 72) * 1000 * (_KBPS_1 if first else _KBPS_2)[rate]
    return bits // samples + (word >> 9 & 1), word & 0xFFFE0C00


def _adts_frame(head: bytes) -> _Frame | None:
    word = int.from_bytes(head[:7])
    if word >> 44 != 0xFFF or word >> 41 & 3 or (word >> 34 & 15) > 12:
        return None
    length = word >> 13 & 0x1FFF
    if length <= (7 if word >> 40 & 1 else 9):
        return None
    return length, word >> 34


_FRAMES: dict[Kind, Callable[[bytes], _Frame | None]] = {"mp3": _mp3_frame, "aac": _adts_frame}


def _two_frames(kind: Kind, sound: bytearray, start: int) -> tuple[bool, int]:
    """Whether two frames in a row follow, and where, or where to look when there is more."""
    frame = _FRAMES[kind]
    at = start
    while (at := sound.find(0xFF, at)) >= 0:
        if at + _FRAME_HEAD > len(sound):
            return False, at
        first = frame(bytes(sound[at : at + _FRAME_HEAD]))
        if first is not None:
            follows = at + first[0]
            if follows + _FRAME_HEAD > len(sound):
                return False, at
            second = frame(bytes(sound[follows : follows + _FRAME_HEAD]))
            if second is not None and second[1] == first[1]:
                return (True, at) if follows + second[0] <= len(sound) else (False, at)
        at += 1
    return False, len(sound)


class _Check:
    """Looks for sound in the first bytes, and leaves out the names in them."""

    def __init__(self, metaint: int | None) -> None:
        self._every = metaint
        self._until_name = metaint or 0
        self._in_name = 0  # bytes left of it
        self._sound = bytearray()
        self._at = dict.fromkeys(_FRAMES, 0)

    def _take(self, data: bytes) -> None:
        if self._every is None:
            self._sound += data
            return
        at = 0
        while at < len(data):
            if self._in_name:
                step = min(self._in_name, len(data) - at)
                self._in_name -= step
            elif self._until_name:
                step = min(self._until_name, len(data) - at)
                self._until_name -= step
                self._sound += data[at : at + step]
            else:
                step = 1
                self._in_name = data[at] * 16
                self._until_name = self._every
            at += step

    def kind(self, data: bytes) -> Kind | None:
        """What it is, with this much more of it, if that can be told."""
        self._take(data)
        if self._sound.startswith(b"OggS"):
            return "other"
        found: dict[int, Kind] = {}
        for kind, start in self._at.items():
            there, self._at[kind] = _two_frames(kind, self._sound, start)
            if there:
                found[self._at[kind]] = kind
        # What looks like the other kind further on is chance.
        return found[min(found)] if found else None


class _Connection:
    """One request to a checked address, and its answer."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._http = h11.Connection(h11.CLIENT, max_incomplete_event_size=MAX_HEAD)
        self._headers: list[tuple[bytes, bytes]] = []
        self._ended = False
        self.status = 0

    def close(self) -> None:
        # Not close(), which waits for the other side.
        self._writer.transport.abort()

    def header(self, name: bytes) -> bytes:
        return next((value for key, value in self._headers if key == name), b"")

    async def ask(self, url: httpx.URL) -> None:
        """Send the request, and read the answer up to its body."""
        if url.scheme == "https":
            name = url.raw_host.decode("ascii")
            await self._writer.start_tls(tls_context(), server_hostname=name)
        request = h11.Request(
            method="GET",
            target=url.raw_path,
            headers=[
                (b"Host", url.netloc),
                (b"User-Agent", USER_AGENT.encode()),
                (b"Icy-MetaData", b"1"),
            ],
        )
        self._writer.write(self._http.send(request) or b"")
        self._http.send(h11.EndOfMessage())
        await self._writer.drain()

        data, searched, room = bytearray(), 0, MAX_HEAD
        while True:
            end = _HEAD_END.search(data, searched)
            if (end.end() if end else len(data)) > room:
                raise Refused("no_answer")
            if end is None:
                searched = max(0, len(data) - 2)
                more = await self._reader.read(_READ)
                if not more:
                    raise Refused("no_answer")
                data += more
                continue
            version = self._read_head(bytes(data[: end.end()]))
            room -= end.end()
            del data[: end.end()]
            searched = 0
            if not 100 <= self.status < 200 or self.status == 101:
                break
        # h11 gets a head that it understands, with only what it needs to find the body's end.
        framing = [
            b"%s: %s\r\n" % (name, value)
            for name, value in self._headers
            if name in (b"content-length", b"transfer-encoding")
        ]
        status = b"HTTP/%s %d \r\n" % (version, self.status)
        self._http.receive_data(b"".join([status, *framing, b"\r\n", data]))

    def _read_head(self, head: bytes) -> bytes:
        """Take the status and the headers, and return the version.

        Stations send lines that are no headers. They are left out.
        """
        status, *lines = head.split(b"\n")
        match = _STATUS.match(status)
        if match is None:
            raise Refused("no_answer")
        self.status = int(match[2])
        parts = [line.partition(b":") for line in lines if b":" in line]
        self._headers = [(name.strip().lower(), value.strip()) for name, _, value in parts]
        return match[1] or b"1.0"

    async def read(self) -> bytes:
        """The next part of the body, or nothing at its end, whatever the reason for that."""
        # A flood of tiny chunks must not keep everything else from its turn.
        await asyncio.sleep(0)
        while not self._ended:
            try:
                event = self._http.next_event()
                if isinstance(event, h11.Data):
                    return bytes(event.data)
                if event is h11.NEED_DATA:
                    self._http.receive_data(await self._reader.read(_READ))
                elif not isinstance(event, h11.Response):
                    self._ended = True
            except (h11.ProtocolError, OSError):
                self._ended = True
        return b""


class Opened:
    """A station that plays. Leaving `async with` closes its connection."""

    def __init__(
        self,
        connection: _Connection,
        start: bytes,
        kind: Kind,
        stream: str,
        metaint: int | None,
    ) -> None:
        self._connection = connection
        self._start = start
        self.kind: Kind = kind
        self.name = clean_name(connection.header(b"icy-name"))
        bitrate = re.match(rb"([0-9]{1,4})(?![0-9])", connection.header(b"icy-br"))
        self.bitrate = (int(bitrate[1]) or None) if bitrate else None  # kbps
        self.stream = stream  # the address to store
        self.metaint = metaint  # bytes of sound between two names

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self._connection.close()

    async def chunks(self) -> AsyncIterator[bytes]:
        """The body as it comes, with the names still in it. Ends when the station does."""
        start, self._start = self._start, b""
        if start:
            yield start
        while True:
            try:
                with _quietly():
                    async with asyncio.timeout(IDLE_SECONDS):
                        data = await self._connection.read()
            except TimeoutError:
                return
            if not data:
                return
            yield data


@dataclass
class _Used:
    """What one opening has used up of its limits."""

    redirects: int = 0
    files: int = 0


class Fetcher:
    """Opens stations. The parameters are for tests only.

    `resolve` gives the addresses of a name, and is called in a thread. `connect` gives a
    connected socket to an address that was checked.
    """

    def __init__(self, resolve: Resolve = look_up, connect: Connect = connect_to) -> None:
        self._resolve = resolve
        self._connect = connect
        self._lookups = threading.BoundedSemaphore(MAX_LOOKUPS)
        self._openings = 0

    async def open(self, address: str) -> Opened:
        """Connect to a station, and check that it sends sound. Raises Refused.

        Use it as `async with await fetcher.open(address) as opened`.
        """
        if self._openings >= MAX_OPENINGS:
            raise Refused("no_answer")
        reason: Reason
        self._openings += 1
        try:
            with _quietly():
                async with asyncio.timeout(OPEN_SECONDS):
                    url = _parse(address)
                    return await self._open(url, await self._check(url), _Used())
        except Refused as refused:
            reason = refused.reason
        except Exception:  # whatever it is, its text may hold the address
            reason = "no_answer"
        finally:
            self._openings -= 1
        raise Refused(reason)  # out here, so that it does not refer to the error

    async def _open(self, url: httpx.URL, found: list[str], used: _Used) -> Opened:
        stream = str(url)
        while True:
            connection = await self._ask(url, found)
            try:
                location = connection.header(b"location")
                if connection.status in (301, 302, 303, 307, 308) and location:
                    used.redirects += 1
                    if used.redirects > MAX_REDIRECTS:
                        raise Refused("no_answer")
                    url = _join(url, location)
                    found = await self._check(url)
                    lines = None
                elif connection.status != 200:
                    raise Refused("no_answer")
                else:
                    opened = await self._judge(connection, stream)
                    if isinstance(opened, Opened):
                        return opened
                    lines = opened
            except BaseException:
                connection.close()
                raise
            connection.close()
            if lines is not None:
                return await self._open_line(lines, used)

    async def _open_line(self, lines: list[str], used: _Used) -> Opened:
        """The first station of a playlist file that is allowed and answers."""
        used.files += 1
        if used.files > MAX_FILES or not lines:
            raise Refused("not_a_stream")
        urls: list[httpx.URL] = []
        for line in lines[:MAX_LINES]:
            with suppress(Refused):
                urls.append(_parse(line))
        urls = list(dict.fromkeys(urls))
        first: Reason | None = None  # why the first one that was tried does not play
        for url in urls:
            reason: Reason
            try:
                async with asyncio.timeout(None if url == urls[-1] else LINE_SECONDS):
                    try:
                        found = await self._check(url)
                    except Refused as refused:
                        if refused.reason == "not_allowed":
                            continue
                        raise
                    return await self._open(url, found, used)
            except Refused as refused:
                reason = refused.reason
            except Exception:  # as in open()
                reason = "no_answer"
            first = first or reason
            if reason != "no_answer":
                break
        raise Refused(first or "not_allowed")

    async def _check(self, url: httpx.URL) -> list[str]:
        """The addresses of the host, all of them public."""
        found = await self._look_up(url.raw_host.decode("ascii"), _port(url))
        if not found:
            raise Refused("no_answer")
        try:
            # The number that was checked is the one to connect to, in its one spelling.
            addresses = [str(ipaddress.ip_address(address)) for address in found]
        except ValueError:
            raise Refused("not_allowed") from None
        if any("%" in address or not is_public(address) for address in addresses):
            raise Refused("not_allowed")
        return list(dict.fromkeys(addresses))

    async def _look_up(self, name: str, port: int) -> list[str]:
        """Resolve in a thread of its own. One that hangs holds up nothing else, not even
        the end of the process, as a thread of the event loop's pool would."""
        # A number, in any spelling that the system takes, needs no lookup and no thread.
        with suppress(OSError, UnicodeError):
            return look_up(name, port, socket.AI_NUMERICHOST)
        if not self._lookups.acquire(blocking=False):
            return []
        loop = asyncio.get_running_loop()
        done: asyncio.Future[None] = loop.create_future()
        found: list[str] = []

        def work() -> None:
            with suppress(Exception):  # a thread would print it, and it names the host
                found.extend(self._resolve(name, port))
            self._lookups.release()
            with suppress(RuntimeError):  # the loop is closed
                loop.call_soon_threadsafe(_settle, done)

        try:
            threading.Thread(target=work, name="radio-lookup", daemon=True).start()
        except Exception:  # there are too many threads, or too little memory
            self._lookups.release()
            return []
        await done
        return found

    async def _ask(self, url: httpx.URL, addresses: list[str]) -> _Connection:
        sock = await self._connected(addresses, _port(url))
        sock.setblocking(False)
        connection = _Connection(*await asyncio.open_connection(sock=sock))
        try:
            await connection.ask(url)
        except BaseException:
            connection.close()
            raise
        return connection

    async def _connected(self, addresses: list[str], port: int) -> socket.socket:
        for address in addresses[:MAX_ADDRESSES]:
            with suppress(OSError):  # as TimeoutError is
                async with asyncio.timeout(CONNECT_SECONDS):
                    return await self._connect(address, port)
        raise Refused("no_answer")

    async def _judge(self, connection: _Connection, stream: str) -> Opened | list[str]:
        """The station, or the addresses in a playlist file."""
        if connection.header(b"content-encoding").lower() not in (b"", b"identity"):
            raise Refused("not_a_stream")
        kind_sent = connection.header(b"content-type").partition(b";")[0].strip().lower()
        type_name = kind_sent.decode("ascii", "replace")
        metaint = _metaint(connection.header(b"icy-metaint"))
        check = _Check(metaint) if type_name in _SOUND_TYPES else None
        listed = True if type_name in playlist_file.TYPES else None

        start = bytearray()
        while True:
            data = await connection.read()
            start += data
            over = not data or len(start) >= MAX_START
            if listed is None:
                listed = playlist_file.begins(start)
            if listed:
                if over:
                    del start[MAX_START:]
                    if playlist_file.is_hls(start):
                        raise Refused("hls")
                    return playlist_file.addresses(start, cut_off=bool(data))
                continue
            kind = check.kind(data) if check else None
            if kind:
                return Opened(connection, bytes(start), kind, stream, metaint)
            if over or (listed is False and check is None):
                raise Refused("not_a_stream" if start else "no_answer")


def _metaint(value: bytes) -> int | None:
    if not value:
        return None
    if re.fullmatch(rb"[0-9]{1,7}", value) is None:
        raise Refused("not_a_stream")  # its names could not be told from its sound
    return int(value) or None
