"""The transcoder itself, with the real ffmpeg, and with one that waits or misbehaves."""

import os
import shutil
import subprocess
import threading
import time
from collections.abc import Callable
from pathlib import Path

import pytest
from mutagen.mp4 import MP4

from fig.jobs import worker
from fig.stream import transcode
from fig.stream.cache import Key, TranscodeCache
from fig.stream.transcode import DISK_FULL, FAILED, FAILED_SECONDS, TOO_SLOW, Transcoder
from tests.stream import conftest as files
from tests.stream.conftest import FakeFfmpeg, wait_for


class Setup:
    def __init__(self, music: Path, cache: Path, library: Path) -> None:
        self.music = music
        self.folder = cache
        self.library = library
        self.now = 1000.0
        self.transcoder = Transcoder(music, TranscodeCache(cache, 10**9), clock=lambda: self.now)

    def key(self, name: str, track_id: int = 1) -> Key:
        status = (self.music / name).stat()
        return Key(track_id, status.st_size, status.st_mtime_ns)

    def copy(self, source: str, name: str) -> str:
        shutil.copyfile(self.library / source, self.music / name)
        return name

    def ask(
        self, name: str, track_id: int = 1, *, is_next: bool = False, length_ms: int | None = 3000
    ) -> str | None:
        return self.transcoder.request(self.key(name, track_id), name, length_ms, is_next=is_next)

    def finish(self) -> None:
        wait_for(lambda: self.transcoder._thread is None, "the transcoder")

    def convert(self, name: str, *, length_ms: int | None = 3000) -> str | None:
        """The message if it fails, and None if the result is in the cache."""
        assert self.ask(name, length_ms=length_ms) is None
        self.finish()
        if self.transcoder.cache.find(self.key(name)) is not None:
            return None
        message = self.ask(name, length_ms=length_ms)
        assert message is not None
        return message

    def result(self, name: str) -> MP4:
        return MP4(self.folder / self.key(name).name)


@pytest.fixture
def setup(tmp_path: Path, library: Path) -> object:
    music = tmp_path / "music"
    music.mkdir()
    made = Setup(music, tmp_path / "transcodes", library)
    yield made
    made.transcoder.stop()


@pytest.mark.parametrize(
    "source", [files.MP3, files.FLAC, files.OGG, files.OPUS, files.AAC, files.ALAC, files.WAV]
)
def test_every_format(setup: Setup, source: str) -> None:
    name = setup.copy(source, f"song{Path(source).suffix}")
    assert setup.convert(name) is None
    result = setup.result(name)
    assert result.info.codec.startswith("mp4a.40")
    assert 0.9 < result.info.length < 3.2
    # No titles, covers, or lyrics, which would only make it larger.
    assert not {key for key in result.tags or {} if key != "\xa9too"}
    assert [file.name for file in setup.folder.iterdir()] == [setup.key(name).name]


def test_the_index_is_at_the_front(setup: Setup) -> None:
    """A browser can then start before it has the whole file."""
    name = setup.copy(files.FLAC, "song.flac")
    setup.convert(name)
    data = (setup.folder / setup.key(name).name).read_bytes()
    assert 0 < data.index(b"moov") < data.index(b"mdat")


@pytest.mark.parametrize(
    ("rate", "channels", "expected"),
    [(96000, 2, (48000, 2)), (44100, 6, (44100, 2)), (22050, 1, (22050, 1))],
)
def test_rate_and_channels(
    setup: Setup, rate: int, channels: int, expected: tuple[int, int]
) -> None:
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine", "-t", "0.5",
         "-ar", str(rate), "-ac", str(channels), str(setup.music / "song.wav")],
        check=True,
    )  # fmt: skip
    assert setup.convert("song.wav", length_ms=500) is None
    info = setup.result("song.wav").info
    assert (info.sample_rate, info.channels) == expected


@pytest.mark.parametrize("name", ["-i.flac", "-dash -y.flac", "%d é 'quote'.flac", "a:b|c.flac"])
def test_awkward_names(setup: Setup, name: str) -> None:
    setup.copy(files.FLAC, name)
    assert setup.convert(name) is None


def test_the_command() -> None:
    command = transcode.ffmpeg_command(Path("/music/-a.flac"), Path("/data/b.part"))
    text = " ".join(command)
    assert text.startswith("ffmpeg -nostdin -v error ")
    assert "-protocol_whitelist file " in text
    assert "-i file:/music/-a.flac -map 0:a:0 -map_metadata -1 " in text
    assert "-c:a aac -b:a 160k -movflags +faststart -f ipod " in text
    assert command[-1] == "file:/data/b.part"


def test_a_script_named_like_a_song_opens_nothing(setup: Setup) -> None:
    """ffmpeg would follow it, and it can name any file of the server."""
    setup.copy(files.FLAC, "inner.flac")
    (setup.music / "song.mp3").write_text("ffconcat version 1.0\nfile inner.flac\n")
    assert setup.convert("song.mp3") == FAILED


# Results that must not be kept.


def test_a_file_cut_in_half(setup: Setup) -> None:
    """ffmpeg 9 logs errors for this and still ends with 0."""
    data = (setup.library / files.FLAC).read_bytes()
    (setup.music / "song.flac").write_bytes(data[: len(data) // 2])
    assert setup.convert("song.flac") == FAILED
    assert list(setup.folder.iterdir()) == []


def test_junk_after_a_complete_song(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    ffmpeg.go()
    real = (ffmpeg.folder / "ffmpeg").read_text().replace("#!/bin/sh", "echo junk >&2")
    ffmpeg.script(real)
    name = setup.copy(files.FLAC, "song.flac")
    assert setup.convert(name, length_ms=3000) is None


@pytest.mark.parametrize("length_ms", [3100, None])
def test_messages_and_a_short_or_unknown_length(
    setup: Setup, ffmpeg: FakeFfmpeg, length_ms: int | None
) -> None:
    ffmpeg.go()
    real = (ffmpeg.folder / "ffmpeg").read_text().replace("#!/bin/sh", "echo read error >&2")
    ffmpeg.script(real)
    name = setup.copy(files.FLAC, "song.flac")
    assert setup.convert(name, length_ms=length_ms) == FAILED


def test_a_full_disk(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    """The real ffmpeg, which may only write 8 KiB."""
    real = shutil.which("ffmpeg", path=os.environ["PATH"].partition(os.pathsep)[2])
    ffmpeg.script(f"trap '' XFSZ\nulimit -f 8\nexec '{real}' \"$@\"")
    name = setup.copy(files.FLAC, "song.flac")
    assert setup.convert(name) == FAILED
    assert list(setup.folder.iterdir()) == []


def test_a_full_disk_has_its_own_message(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    ffmpeg.script("echo 'Error writing trailer: No space left on device' >&2; exit 228")
    name = setup.copy(files.FLAC, "song.flac")
    assert setup.convert(name) == DISK_FULL


@pytest.mark.parametrize("script", ["exit 0", "exit 3", "yes error | head -c 5000000 >&2; exit 1"])
def test_no_result(setup: Setup, ffmpeg: FakeFfmpeg, script: str) -> None:
    ffmpeg.script(script)
    name = setup.copy(files.FLAC, "song.flac")
    assert setup.convert(name) == FAILED


def test_no_ffmpeg(setup: Setup, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("PATH", str(tmp_path))
    assert setup.convert(setup.copy(files.FLAC, "song.flac")) == FAILED


def test_the_time_limit(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    setup.transcoder._time_limit = 0.3
    name = setup.copy(files.FLAC, "song.flac")
    assert setup.convert(name) == TOO_SLOW
    assert list(setup.folder.iterdir()) == []


def test_a_failure_is_remembered_for_a_minute(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    ffmpeg.script(f"echo x >> '{ffmpeg.folder}/started'; exit 1")
    name = setup.copy(files.FLAC, "song.flac")
    assert setup.convert(name) == FAILED
    setup.now += FAILED_SECONDS - 1
    assert setup.ask(name) == FAILED
    assert len(ffmpeg.started()) == 1

    os.utime(setup.music / name, (1, 1))  # a changed file is worth a try
    assert setup.ask(name) is None
    setup.finish()
    assert len(ffmpeg.started()) == 2
    setup.now += FAILED_SECONDS
    assert setup.ask(name) is None
    setup.finish()
    assert len(ffmpeg.started()) == 3


@pytest.mark.parametrize("change", ["touched", "gone"])
def test_a_file_that_changes_meanwhile(setup: Setup, ffmpeg: FakeFfmpeg, change: str) -> None:
    """Neither kept nor a failure: the next prepare looks at the file."""
    name = setup.copy(files.FLAC, "song.flac")
    key = setup.key(name)
    setup.ask(name)
    ffmpeg.wait_for_start(1)
    if change == "touched":
        os.utime(setup.music / name, (1, 1))
    else:
        (setup.music / name).unlink()
    ffmpeg.go()
    setup.finish()
    assert list(setup.folder.iterdir()) == []
    assert setup.transcoder.cache.find(key) is None
    assert setup.transcoder._failures == {}


# Order.


def test_order(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    """By hand before next, and then the one that was asked for last."""
    names = [setup.copy(files.OGG, f"{n}.ogg") for n in range(8)]
    setup.ask(names[0], 100, is_next=True)
    ffmpeg.wait_for_start(1)
    setup.ask(names[1], 101, is_next=True)
    setup.ask(names[2], 102)
    setup.ask(names[3], 103)
    setup.ask(names[4], 104, is_next=True)
    setup.ask(names[5], 105, is_next=True)
    assert setup.transcoder.is_pending(104, is_next=False)  # moves up
    assert setup.transcoder.is_pending(103, is_next=True)  # does not move down
    assert setup.transcoder.is_pending(103, is_next=False)  # asking again changes nothing
    assert not setup.transcoder.is_pending(999, is_next=False)
    ffmpeg.go()
    setup.finish()
    # The first was running already, and was not stopped.
    assert ffmpeg.started() == ["0.ogg", "4.ogg", "3.ogg", "2.ogg", "5.ogg", "1.ogg"]


def test_the_same_track_twice_runs_once(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    first, second = setup.copy(files.OGG, "1.ogg"), setup.copy(files.OGG, "2.ogg")
    setup.ask(first, 1)
    ffmpeg.wait_for_start(1)
    for _ in range(3):
        setup.ask(first, 1)
        setup.ask(second, 2)
        setup.ask(second, 2, is_next=True)
    ffmpeg.go()
    setup.finish()
    setup.ask(first, 1)  # in the cache by now
    setup.finish()
    assert ffmpeg.started() == ["1.ogg", "2.ogg"]


def test_one_at_a_time(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    ffmpeg.script(
        f'mkdir "{ffmpeg.folder}/busy" || touch "{ffmpeg.folder}/two"\n'
        f'sleep 0.05; rmdir "{ffmpeg.folder}/busy"; exit 1'
    )
    names = [setup.copy(files.OGG, f"{n}.ogg") for n in range(5)]
    threads = [
        threading.Thread(target=setup.ask, args=(name, number)) for number, name in enumerate(names)
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    setup.finish()
    assert len(setup.transcoder._failures) == 5
    assert not (ffmpeg.folder / "two").exists()


def test_a_limit_on_what_waits(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    name = setup.copy(files.OGG, "song.ogg")
    setup.ask(name, 1)
    ffmpeg.wait_for_start(1)
    setup.ask(name, 2)
    for number in range(3, 3 + transcode.MOST_WAITING):
        setup.ask(name, number, is_next=True)
    assert len(setup.transcoder._waiting) == transcode.MOST_WAITING
    assert setup.transcoder.is_pending(2, is_next=False)
    assert not setup.transcoder.is_pending(3, is_next=True)


def test_background_jobs_wait_meanwhile(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    setup.ask(setup.copy(files.OGG, "song.ogg"))
    ffmpeg.wait_for_start(1)
    assert worker._holders == 1
    ffmpeg.go()
    wait_for(lambda: worker._holders == 0, "the end of the pause")


# Stopping.


def gone(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    return False


def group_gone(group: int) -> bool:
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return True
    return False


@pytest.fixture
def running(setup: Setup, ffmpeg: FakeFfmpeg) -> Callable[[], int]:
    def start() -> int:
        """A transcode that never ends, with a child of its own, and its process ID."""
        ffmpeg.script(
            f'for a; do :; done; : > "${{a#file:}}"\necho $$ >> "{ffmpeg.folder}/started"\n'
            "sleep 1000 & wait"
        )
        setup.ask(setup.copy(files.OGG, "song.ogg"))
        ffmpeg.wait_for_start(1)
        return int(ffmpeg.started()[0])

    return start


def test_stop_kills_ffmpeg(setup: Setup, running: Callable[[], int]) -> None:
    pid = running()
    assert os.getpgid(pid) == pid != os.getpgrp()
    assert len(list(setup.folder.iterdir())) == 1
    setup.ask(setup.copy(files.OGG, "waiting.ogg"), 2)
    began = time.monotonic()
    setup.transcoder.stop()
    assert time.monotonic() - began < 3
    assert gone(pid)
    # The child is killed too, but it is there until the system, now its parent, has reaped it.
    wait_for(lambda: group_gone(pid), "the end of ffmpeg's child")
    assert list(setup.folder.iterdir()) == []
    assert worker._holders == 0
    assert setup.transcoder._failures == {}


def test_nothing_starts_between_stop_and_start(setup: Setup, ffmpeg: FakeFfmpeg) -> None:
    ffmpeg.go()
    name = setup.copy(files.OGG, "song.ogg")
    setup.transcoder.stop()
    assert setup.ask(name) is None
    assert setup.transcoder._thread is None
    setup.transcoder.start()
    assert setup.convert(name) is None
