"""Tracks for the fixture files, and a stand-in for ffmpeg that waits for permission."""

import os
import shutil
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi import FastAPI

from fig.config import Settings
from fig.db import Database
from fig.library.tags import read_tags
from fig.stream.transcode import Transcoder
from tests.factories import make_track

LIMIT = 20.0

MP3 = "Alex Band/First Light/01 Morning.mp3"
FLAC = "Alex Band/First Light/02 Noon.flac"
OGG = "Alex Band/First Light/03 Dusk.ogg"
OPUS = "Sam Trio/Second Wind/01 Breeze.opus"
AAC = "Sam Trio/Second Wind/02 Gust.m4a"
ALAC = "Sam Trio/Second Wind/03 Calm.m4a"
WAV = "Sam Trio/Second Wind/04 Still.wav"

type AddTrack = Callable[..., int]


def wait_for(condition: Callable[[], object], what: str = "the condition") -> None:
    give_up = time.monotonic() + LIMIT
    while not condition():
        assert time.monotonic() < give_up, f"waited too long for {what}"
        time.sleep(0.01)


def open_files(folder: Path) -> list[str]:
    """What this process has open under the folder."""
    found = []
    for fd in Path("/proc/self/fd").iterdir():
        try:
            target = os.readlink(fd)
        except FileNotFoundError:
            continue
        if Path(target).is_relative_to(folder):
            found.append(target)
    return found


@pytest.fixture
def add_track(settings: Settings, db: Database, library: Path) -> AddTrack:
    """Copy a file of the library to `name` in the music folder, and add its track."""

    def add(source: str | Path = FLAC, name: str | None = None, **columns: object) -> int:
        name = name or str(source)
        target = settings.music_dir / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(library / source, target)
        tags = read_tags(target)
        found = {
            "codec": tags.codec,
            "container": tags.container,
            "bitrate": tags.bitrate,
            "length_ms": tags.length_ms,
        }
        with db.write() as conn:
            return make_track(conn, **{"path": name, **found, **columns})

    return add


@pytest.fixture
def transcoder(app: FastAPI) -> Iterator[Transcoder]:
    found: Transcoder = app.state.transcoder
    yield found
    found.stop()


@dataclass
class FakeFfmpeg:
    """Notes each start, and waits for go() before it becomes the real ffmpeg."""

    folder: Path

    def started(self) -> list[str]:
        """The names of the files, in the order they were started."""
        log = self.folder / "started"
        return log.read_text().splitlines() if log.exists() else []

    def wait_for_start(self, count: int) -> None:
        wait_for(lambda: len(self.started()) >= count, f"start {count}")

    def go(self) -> None:
        (self.folder / "go").touch()

    def script(self, text: str) -> None:
        """Replace what it does."""
        program = self.folder / "ffmpeg"
        program.write_text(f"#!/bin/sh\n{text}\n")
        program.chmod(0o755)


@pytest.fixture
def ffmpeg(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> FakeFfmpeg:
    real = shutil.which("ffmpeg")
    folder = tmp_path / "bin"
    folder.mkdir()
    fake = FakeFfmpeg(folder)
    fake.script(
        f'for a in "$@"; do case "$a" in file:*.part) ;; file:*) echo "${{a##*/}}" >> '
        f'"{folder}/started" ;; esac; done\n'
        f'while [ ! -e "{folder}/go" ]; do sleep 0.02; done\n'
        f'exec "{real}" "$@"'
    )
    monkeypatch.setenv("PATH", f"{folder}{os.pathsep}{os.environ['PATH']}")
    return fake
