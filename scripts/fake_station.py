#!/usr/bin/env python3
"""Run fig with radio on against a made-up station, for the browser smoke test.

Usage: fake_station.py

It reads the FIG_* settings as the server does, listens on a free port of 127.0.0.1, and
serves http://radio.example.com/live from a tone that this process makes. It is not part of
the package, and no setting of fig does what it does.

Nothing can leave the machine:

- The fetcher of radio finds radio.example.com at a public address, and connects that one
  address to the made-up station on the loopback. Every other connection is refused.
- Every other provider is off. Only the radio routes see them as on, and the transport that
  they would use refuses, the station directory included.
- In this process, a socket connects only to the loopback, and only localhost is looked up.
"""

import asyncio
import ipaddress
import os
import socket
import socketserver
import subprocess
import threading
import time
from dataclasses import replace
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI

from fig.app import create_app
from fig.config import Settings
from fig.providers import service
from fig.radio.fetch import Fetcher

STATION = "radio.example.com"
TITLE = "Alex Trio - Paper Lanterns"
# Any globally routable address does. Nothing connects to it.
PUBLIC_ADDRESS = "1.1.1.1"
KBPS = 128
BYTES_PER_SECOND = KBPS * 1000 // 8
# At once, as stations do, and then as fast as it plays. It is what a listener has in reserve
# until the first break, so the test knows how far the browser can be ahead.
BURST_SECONDS = 4
NAME_EVERY = 16_000


def make_sound() -> bytes:
    """Ten seconds of a tone, as frames that can follow each other without end."""
    return subprocess.run(
        [
            "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi",
            "-i", "sine=frequency=330:sample_rate=44100:duration=10",
            "-af", "volume=0.2", "-c:a", "libmp3lame", "-b:a", f"{KBPS}k",
            "-reservoir", "0", "-write_xing", "0", "-id3v2_version", "0", "-f", "mp3", "pipe:1",
        ],
        check=True,
        capture_output=True,
    ).stdout  # fmt: skip


def name_block(title: str) -> bytes:
    text = f"StreamTitle='{title}';".encode()
    units = -(-len(text) // 16)
    return bytes([units]) + text.ljust(units * 16, b"\0")


class Station(socketserver.ThreadingTCPServer):
    """A station on the loopback, which sends its sound at the speed it plays."""

    daemon_threads = True

    def __init__(self, sound: bytes) -> None:
        self.sound = sound
        super().__init__(("127.0.0.1", 0), _Listener)

    @property
    def port(self) -> int:
        return int(self.server_address[1])


class _Listener(socketserver.BaseRequestHandler):
    server: Station

    def handle(self) -> None:
        self.request.recv(4096)
        head = (
            "HTTP/1.1 200 OK\r\nContent-Type: audio/mpeg\r\nicy-name: Example Jazz\r\n"
            f"icy-br: {KBPS}\r\nicy-metaint: {NAME_EVERY}\r\n\r\n"
        )
        sound, sent, named = self.server.sound, 0, False
        start = time.monotonic() - BURST_SECONDS
        try:
            self.request.sendall(head.encode())
            while True:
                at = sent % len(sound)
                part = (sound[at:] + sound)[:NAME_EVERY]
                # The name once, and then empty blocks, which mean that nothing changed.
                self.request.sendall(part + (b"\0" if named else name_block(TITLE)))
                named = True
                sent += len(part)
                time.sleep(max(0.0, start + sent / BYTES_PER_SECOND - time.monotonic()))
        except OSError:
            return  # fig has left


def station_fetcher(port: int) -> Fetcher:
    """A fetcher that reaches the station on `port` of the loopback, and nothing else."""

    def resolve(name: str, _port: int) -> list[str]:
        return [PUBLIC_ADDRESS] if name == STATION else []

    async def connect(address: str, wanted: int) -> socket.socket:
        if (address, wanted) != (PUBLIC_ADDRESS, 80):
            raise ConnectionRefusedError("only the made-up station can be reached")
        sock = socket.socket()
        sock.setblocking(False)
        await asyncio.get_running_loop().sock_connect(sock, ("127.0.0.1", port))
        return sock

    return Fetcher(resolve=resolve, connect=connect)


def _refuse(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("nothing leaves this server", request=request)


def refusing_transport() -> httpx.BaseTransport:
    return httpx.MockTransport(_refuse)


def build_app(settings: Settings, station_port: int) -> FastAPI:
    """The app with radio on, and every other way out closed."""
    service.network_transport = refusing_transport
    # Everything is built with providers off, also the settings that the job processes get.
    app = create_app(replace(settings, providers_enabled=False))
    # The radio routes ask these, and nothing that was built above does.
    app.state.settings = replace(settings, providers_enabled=True)
    app.state.radio_fetcher = station_fetcher(station_port)
    return app


def _is_local(host: object) -> bool:
    if host in (None, "localhost", b"localhost"):
        return True
    try:
        return ipaddress.ip_address(str(host)).is_loopback
    except ValueError:
        return False


def keep_to_this_machine() -> None:
    """A second wall: no socket of this process connects away from the loopback."""
    look_up = socket.getaddrinfo
    connect, connect_ex = socket.socket.connect, socket.socket.connect_ex

    def check(sock: socket.socket, address: Any) -> None:
        if sock.family != socket.AF_UNIX and not _is_local(address[0]):
            raise ConnectionRefusedError("nothing leaves this server")

    def local_connect(sock: socket.socket, address: Any) -> None:
        check(sock, address)
        connect(sock, address)

    def local_connect_ex(sock: socket.socket, address: Any) -> int:
        check(sock, address)
        return connect_ex(sock, address)

    def local_look_up(host: Any, port: Any, *args: Any, **kwargs: Any) -> Any:
        flags = kwargs.get("flags", args[3] if len(args) > 3 else 0)
        if not flags & socket.AI_NUMERICHOST and not _is_local(host):
            raise socket.gaierror("nothing is looked up on this server")
        return look_up(host, port, *args, **kwargs)

    socket.socket.connect = local_connect  # type: ignore[method-assign]
    socket.socket.connect_ex = local_connect_ex  # type: ignore[method-assign]
    socket.getaddrinfo = local_look_up


def main() -> None:
    keep_to_this_machine()
    # For the job processes, which read the environment on their own.
    os.environ["FIG_PROVIDERS_ENABLED"] = "false"
    station = Station(make_sound())
    threading.Thread(target=station.serve_forever, daemon=True).start()
    app = build_app(Settings.from_env(), station.port)
    # asyncio's own loop, so that its connections go through the sockets that are kept in.
    uvicorn.run(
        app,
        host="127.0.0.1",
        port=0,
        loop="asyncio",
        access_log=False,
        timeout_graceful_shutdown=3,
    )


if __name__ == "__main__":
    main()
