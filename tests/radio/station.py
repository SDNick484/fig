"""Made-up stations on the loopback, and a network that has only them.

    async with Net() as net:
        await net.station("radio.example.com", answer(MP3 * 100))
        async with await net.fetcher.open("http://radio.example.com/") as opened: ...

A station listens on the loopback, but the fetcher sees it at a public address, and any
other connection is refused. `net.asked` holds the lookups, `net.connected` the addresses
that the fetcher wanted, and `net.requests` what the stations were sent.
"""

import asyncio
import socket
import ssl
from collections.abc import Awaitable, Callable
from types import TracebackType
from typing import Self

from fig.radio.fetch import Fetcher

# Any globally routable address does. Nothing connects to it.
PUBLIC_ADDRESS = "1.1.1.1"
MP3 = b"\xff\xfb\x90\x00" + bytes(413)  # one frame, 128 kbps at 44.1 kHz
ADTS = b"\xff\xf1\x50\x80\x20\x1f\xfc" + bytes(249)  # one frame of 256 bytes
OGG = b"OggS\x00\x02" + bytes(100)

Handler = Callable[[asyncio.StreamWriter], Awaitable[None]]


def answer(
    body: bytes = b"",
    kind: str | None = "audio/mpeg",
    *headers: str | bytes,
    status: str = "HTTP/1.1 200 OK",
) -> bytes:
    lines = [status, *([f"Content-Type: {kind}"] if kind else []), *headers]
    coded = [line if isinstance(line, bytes) else line.encode() for line in lines]
    return b"\r\n".join(coded) + b"\r\n\r\n" + body


def redirect(to: str) -> bytes:
    return answer(b"", None, f"Location: {to}", status="HTTP/1.1 302 Found")


def with_names(sound: bytes, every: int, *names: bytes) -> bytes:
    """The sound with a block after each `every` bytes: the names, and then empty ones."""
    out, left = b"", list(names)
    for at in range(0, len(sound), every):
        part = sound[at : at + every]
        out += part
        if len(part) == every:
            name = left.pop(0) if left else b""
            blocks = -(-len(name) // 16)
            out += bytes([blocks]) + name.ljust(blocks * 16, b"\0")
    return out


class Net:
    def __init__(self) -> None:
        self.fetcher = Fetcher(resolve=self.resolve, connect=self.connect)
        self.addresses: dict[str, list[str]] = {}  # by name, for DNS answers
        self.asked: list[str] = []
        self.connected: list[tuple[str, int]] = []
        self.requests: list[bytes] = []
        self.closed = asyncio.Event()  # a station saw its connection end
        self._ports: dict[tuple[str, int], int] = {}
        self._servers: list[asyncio.Server] = []

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        for server in self._servers:
            server.close()
        await asyncio.sleep(0)

    async def station(
        self,
        name: str,
        reply: bytes | Handler,
        *,
        port: int = 80,
        address: str = PUBLIC_ADDRESS,
        tls: ssl.SSLContext | None = None,
        stays: bool = True,
    ) -> None:
        """Answer every request with `reply`. It then waits for the end, unless not `stays`."""
        self.addresses.setdefault(name, [address])

        async def serve(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                self.requests.append(await reader.readuntil(b"\r\n\r\n"))
                if isinstance(reply, bytes):
                    writer.write(reply)
                    await writer.drain()
                else:
                    await reply(writer)
                if stays:
                    await reader.read()
                    self.closed.set()
            except (OSError, asyncio.IncompleteReadError):
                self.closed.set()
            finally:
                writer.transport.abort()

        server = await asyncio.start_server(serve, "127.0.0.1", 0, ssl=tls)
        self._servers.append(server)
        self._ports[address, port] = server.sockets[0].getsockname()[1]

    def resolve(self, name: str, port: int) -> list[str]:
        self.asked.append(name)
        if name in self.addresses:
            return self.addresses[name]
        # Numbers in every spelling that the system's own resolver takes, and no lookup.
        found = socket.getaddrinfo(name, port, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)
        return [str(info[4][0]) for info in found]

    async def connect(self, address: str, port: int) -> socket.socket:
        self.connected.append((address, port))
        if (address, port) not in self._ports:
            raise ConnectionRefusedError(f"nothing at {address}")
        sock = socket.socket()
        sock.setblocking(False)
        target = ("127.0.0.1", self._ports[address, port])
        await asyncio.get_running_loop().sock_connect(sock, target)
        return sock
