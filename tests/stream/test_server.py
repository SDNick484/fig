"""With a real server and real connections: big files, and clients that go away."""

import os
import resource
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from fig.config import Settings
from fig.db import Database
from tests.factories import make_track
from tests.stream.conftest import LIMIT, wait_for

GIB = 1024**3


class Server:
    def __init__(self, settings: Settings) -> None:
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            self.port = probe.getsockname()[1]
        env = {
            **os.environ,
            "FIG_MUSIC_DIR": str(settings.music_dir),
            "FIG_DATA_DIR": str(settings.data_dir),
        }
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "--factory", "fig.app:create_app_from_env",
             "--port", str(self.port), "--timeout-graceful-shutdown", "1"],
            env=env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )  # fmt: skip
        self.music = settings.music_dir
        wait_for(self._answers, "the server")

    def _answers(self) -> bool:
        assert self.process.poll() is None
        with socket.socket() as probe:
            return probe.connect_ex(("127.0.0.1", self.port)) == 0

    def get(self, path: str, *headers: str) -> socket.socket:
        """Send a request, and read nothing yet."""
        client = socket.create_connection(("127.0.0.1", self.port), timeout=LIMIT)
        lines = [f"GET {path} HTTP/1.1", "Host: localhost", *headers, "", ""]
        client.sendall("\r\n".join(lines).encode())
        return client

    def open_songs(self) -> int:
        count = 0
        for fd in Path(f"/proc/{self.process.pid}/fd").iterdir():
            try:
                count += Path(os.readlink(fd)).is_relative_to(self.music)
            except FileNotFoundError:
                continue
        return count

    def memory(self) -> int:
        pages = int(Path(f"/proc/{self.process.pid}/statm").read_text().split()[1])
        return pages * resource.getpagesize()


@pytest.fixture
def server(settings: Settings) -> Iterator[Server]:
    made = Server(settings)
    yield made
    made.process.kill()
    made.process.wait()


@pytest.fixture
def big(settings: Settings, db: Database) -> str:
    """The URL of a file of 1 GiB that takes no space on the disk."""
    with (settings.music_dir / "big.wav").open("wb") as file:
        file.truncate(GIB)
    with db.write() as conn:
        track = make_track(conn, path="big.wav", codec="wav", container="wav")
    return f"/api/stream/{track}/original"


def test_clients_that_go_away_and_one_that_stays(big: str, server: Server) -> None:
    before = server.memory()
    # More than there are threads for files.
    clients = [server.get(big) for _ in range(24)]
    for client in clients:
        assert client.recv(12) == b"HTTP/1.1 200"
    wait_for(lambda: server.open_songs() == 24, "all downloads")
    assert server.memory() - before < 100 * 1024**2

    # They read nothing, so they are all stuck half way, and hold up nobody.
    began = time.monotonic()
    with server.get(big, f"Range: bytes={GIB - 2}-", "Connection: close") as client:
        assert client.makefile("rb").read().endswith(b"\r\n\r\n\0\0")
    assert time.monotonic() - began < 5

    for client in clients:
        client.close()
    wait_for(lambda: server.open_songs() == 0, "the files to be closed")


def test_a_paused_player_does_not_hold_up_a_stop(big: str, server: Server) -> None:
    with server.get(big) as client:
        assert client.recv(12) == b"HTTP/1.1 200"
        began = time.monotonic()
        server.process.send_signal(signal.SIGTERM)
        server.process.wait(LIMIT)
        assert time.monotonic() - began < 10
