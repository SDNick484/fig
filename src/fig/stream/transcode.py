"""Convert tracks to AAC with ffmpeg, one at a time, ahead of all background jobs."""

import contextlib
import errno
import logging
import os
import selectors
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mutagen
from mutagen.mp4 import MP4

from fig.config import Settings
from fig.jobs.worker import foreground
from fig.stream.cache import Key, TranscodeCache
from fig.stream.files import FileMissing, LibraryUnavailable, open_in_library

log = logging.getLogger(__name__)

TIME_LIMIT = 10 * 60.0
# A failed track is not tried again for this long, whoever asks.
FAILED_SECONDS = 60.0
# Beyond this, the ones that matter least are forgotten. A client that still wants its
# track asks again within a second, which puts it back.
MOST_WAITING = 32

_STOP_LIMIT = 5.0
_CHECK_EVERY = 0.1  # how soon a stop or the time limit is noticed
_KEPT_MESSAGES = 2000
# How much of the length in the header must be there if ffmpeg logged errors.
_COMPLETE = 0.98

FAILED = "This track could not be converted"
TOO_SLOW = "This track took too long to convert"
DISK_FULL = "The server has no space left to convert this track"

# The formats that the scanner accepts. Without a list, a playlist or a script for ffmpeg
# that is named like a song would make it open other files, also outside the library.
_DEMUXERS = "aac,ac3,aiff,ape,asf,dsf,eac3,flac,iff,mov,mp3,mpc,mpc8,ogg,tak,tta,w64,wav,wv"
_LIMITS = (
    "aformat=sample_rates=8000|11025|12000|16000|22050|24000|32000|44100|48000"
    ":channel_layouts=mono|stereo"
)


def ffmpeg_command(source: Path, target: Path) -> list[str]:
    """The arguments. The file: prefix also keeps a name from being taken for an option."""
    # fmt: off
    return [
        "ffmpeg", "-nostdin", "-v", "error", "-y",
        "-protocol_whitelist", "file", "-format_whitelist", _DEMUXERS, "-i", f"file:{source}",
        "-map", "0:a:0", "-map_metadata", "-1", "-map_chapters", "-1", "-af", _LIMITS,
        "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", "-f", "ipod", f"file:{target}",
    ]
    # fmt: on


class _Failed(Exception):
    """`args[0]` is for the listener. `detail` is for the log, and may hold a path."""

    def __init__(self, message: str, detail: str) -> None:
        super().__init__(message)
        self.detail = detail


class _Stopped(Exception):
    """The app is stopping."""


@dataclass(slots=True)
class _Work:
    key: Key
    path: str  # relative to the library
    length_ms: int | None
    is_next: bool
    asked: int  # counts up


def _urgency(work: _Work) -> tuple[bool, int]:
    """The larger goes first. What was asked for last is what a listener is waiting for now."""
    return not work.is_next, work.asked


class Transcoder:
    """Its thread, and the pause of the background jobs, last while there is something to do."""

    def __init__(
        self,
        music_dir: Path,
        cache: TranscodeCache,
        *,
        time_limit: float = TIME_LIMIT,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache = cache
        self._music_dir = music_dir
        self._time_limit = time_limit
        self._clock = clock
        self._stopping = threading.Event()
        self._lock = threading.Lock()  # guards everything below
        self._thread: threading.Thread | None = None
        self._running: _Work | None = None
        self._waiting: dict[int, _Work] = {}  # by track
        self._asked = 0
        self._failures: dict[Key, tuple[float, str]] = {}  # until when, and the message

    def start(self) -> None:
        """Accept work again after stop(). A new one already does."""
        self._stopping.clear()

    def stop(self) -> None:
        """End ffmpeg, and forget what is waiting."""
        self._stopping.set()
        with self._lock:
            self._waiting.clear()
            thread = self._thread
        if thread is not None:
            thread.join(_STOP_LIMIT)

    def is_pending(self, track_id: int, *, is_next: bool) -> bool:
        """Whether the track is running or waiting. Touches no file, so it is cheap to poll.

        A waiting track that was asked for as the next one moves up when it is asked for by
        hand, and never moves down.
        """
        with self._lock:
            return self._is_pending(track_id, is_next)

    def _is_pending(self, track_id: int, is_next: bool) -> bool:
        if self._running is not None and self._running.key.track_id == track_id:
            return True
        work = self._waiting.get(track_id)
        if work is None:
            return False
        if work.is_next and not is_next:
            work.is_next = False
            work.asked = self._number()
        return True

    def _number(self) -> int:
        self._asked += 1
        return self._asked

    def request(self, key: Key, path: str, length_ms: int | None, *, is_next: bool) -> str | None:
        """Have a track converted. The answer is None, or why that failed a moment ago."""
        with self._lock:
            if self._is_pending(key.track_id, is_next):
                return None
            until, message = self._failures.get(key, (0.0, ""))
            if message and self._clock() < until:
                return message
            if self._stopping.is_set():
                return None
            self._waiting[key.track_id] = _Work(key, path, length_ms, is_next, self._number())
            if len(self._waiting) > MOST_WAITING:
                least = min(self._waiting.values(), key=_urgency)
                del self._waiting[least.key.track_id]
            if self._thread is None:
                thread = threading.Thread(target=self._work_off, name="fig-transcode", daemon=True)
                thread.start()
                self._thread = thread  # it needs the lock before it can end
        return None

    # The thread.

    def _work_off(self) -> None:
        with foreground():
            while (work := self._take()) is not None:
                message = None
                try:
                    message = self._convert(work)
                except Exception:
                    log.exception("track %d could not be converted", work.key.track_id)
                    message = FAILED
                self._finish(work, message)

    def _take(self) -> _Work | None:
        with self._lock:
            if self._stopping.is_set() or not self._waiting:
                self._thread = None
                return None
            work = max(self._waiting.values(), key=_urgency)
            del self._waiting[work.key.track_id]
            self._running = work
            return work

    def _finish(self, work: _Work, message: str | None) -> None:
        now = self._clock()
        with self._lock:
            self._running = None
            self._failures = {k: v for k, v in self._failures.items() if now < v[0]}
            if message is not None:
                self._failures[work.key] = (now + FAILED_SECONDS, message)

    def _convert(self, work: _Work) -> str | None:
        """Why it failed. None also when it was stopped, or when the file is not the same any
        more: the next prepare looks at the file and finds out what to do."""
        source = self._real_path(work)
        if source is None or self.cache.find(work.key) is not None:
            return None
        part = self.cache.part(work.key)
        try:
            self._encode(source, part, work.length_ms)
            if self._real_path(work) != source:
                return None
            self.cache.add(work.key, part)
        except _Stopped:
            return None
        except (_Failed, OSError) as error:
            if self._real_path(work) != source:
                return None
            detail = error.detail if isinstance(error, _Failed) else error.strerror
            log.warning("track %d could not be converted: %s", work.key.track_id, detail)
            if isinstance(error, _Failed):
                return str(error)
            return DISK_FULL if error.errno in (errno.ENOSPC, errno.EDQUOT) else FAILED
        finally:
            part.unlink(missing_ok=True)
        return None

    def _real_path(self, work: _Work) -> Path | None:
        """Where the file is, inside the library, if it is still the one that was asked for."""
        try:
            with open_in_library(self._music_dir, work.path) as file:
                same = (file.size, file.mtime_ns) == (work.key.size, work.key.mtime_ns)
                return file.path if same else None
        except (FileMissing, LibraryUnavailable):
            return None

    def _encode(self, source: Path, part: Path, length_ms: int | None) -> None:
        code, messages = self._run(ffmpeg_command(source, part))
        if code != 0:
            full = os.strerror(errno.ENOSPC) in messages
            raise _Failed(DISK_FULL if full else FAILED, messages or f"ffmpeg ended with {code}")
        try:
            info: Any = MP4(part).info
        except mutagen.MutagenError as error:
            raise _Failed(FAILED, f"unreadable result: {error}") from error
        seconds = info.length
        if seconds <= 0:
            raise _Failed(FAILED, f"no sound: {messages}")
        # ffmpeg ends with 0 after a read error or a file cut in half, and says so only in its
        # messages. It also has messages about junk around sound that is complete.
        if messages and (not length_ms or seconds * 1000 < _COMPLETE * length_ms):
            raise _Failed(FAILED, f"incomplete, {seconds:.1f} seconds: {messages}")
        with part.open("rb") as file:
            os.fsync(file.fileno())  # so that a power cut cannot leave a damaged file

    def _run(self, command: list[str]) -> tuple[int, str]:
        """Run ffmpeg to its end, and return its exit code and the last of its messages."""
        deadline = time.monotonic() + self._time_limit

        def check() -> None:
            if self._stopping.is_set():
                raise _Stopped
            if time.monotonic() >= deadline:
                raise _Failed(TOO_SLOW, f"stopped after {self._time_limit:g} seconds")

        messages = b""
        with subprocess.Popen(  # noqa: S603 - a list, and the names have a file: prefix
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            process_group=0,
        ) as process:
            assert process.stderr is not None  # noqa: S101
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(process.stderr, selectors.EVENT_READ)
                    while True:
                        check()
                        if selector.select(_CHECK_EVERY):
                            data = os.read(process.stderr.fileno(), 65536)
                            if not data:
                                break
                            messages = (messages + data)[-_KEPT_MESSAGES:]
                while True:
                    check()
                    with contextlib.suppress(subprocess.TimeoutExpired):
                        code = process.wait(_CHECK_EVERY)
                        break
            finally:
                if process.returncode is None:  # not reaped, so the id is still its own
                    os.killpg(process.pid, signal.SIGKILL)
        return code, messages.decode(errors="replace").strip()


def make_transcoder(settings: Settings) -> Transcoder:
    folder = settings.data_dir / "transcodes"
    cache = TranscodeCache(folder, settings.transcode_cache_mb * 1024 * 1024)
    return Transcoder(settings.music_dir, cache)
