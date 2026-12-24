"""Decodes a file to mono samples with ffmpeg, a block at a time."""

import subprocess
import threading
from collections.abc import Generator
from pathlib import Path
from typing import IO

import mutagen
import numpy as np
from numpy.typing import NDArray

BLOCK_SECONDS = 10
# Keeps blocks small at the rates of DSD files, which are in the millions.
_MAX_BLOCK_SAMPLES = 2_000_000
_SAMPLE = np.dtype("<f4")
_KEPT_MESSAGES = 2000
# How much of the length in the header must be there if ffmpeg logged errors.
_COMPLETE = 0.98


class DecodeError(Exception):
    """The file has no sound, or it could not be decoded to its end."""


class _Messages(threading.Thread):
    """Empties ffmpeg's error output, so that it never blocks, and keeps the end of it."""

    def __init__(self, stream: IO[bytes]) -> None:
        super().__init__(daemon=True)
        self._stream = stream
        self._tail = b""
        self.start()

    def run(self) -> None:
        while data := self._stream.read1(65536):  # type: ignore[attr-defined]
            self._tail = (self._tail + data)[-_KEPT_MESSAGES:]

    def text(self) -> str:
        self.join()
        return self._tail.decode(errors="replace").strip()


def _command(path: Path, sample_rate: int) -> list[str]:
    # fmt: off
    return [
        "ffmpeg", "-nostdin", "-v", "error",
        "-protocol_whitelist", "file,pipe", "-i", f"file:{path}",
        "-map", "0:a:0",
        # Strawberry's mono is the mean of left and right. Without the limit of 1,
        # ffmpeg's is 1.41 times that.
        "-ac", "1", "-rematrix_maxval", "1",
        "-ar", str(sample_rate), "-c:a", "pcm_f32le", "-f", "f32le", "pipe:1",
    ]
    # fmt: on


def _length_in_header(path: Path) -> float | None:
    try:
        file = mutagen.File(path)
    except (mutagen.MutagenError, OSError):
        return None
    return (file.info.length or None) if file is not None else None


def decode_mono(path: Path, sample_rate: int) -> Generator[NDArray[np.float32]]:
    """Blocks of 10 seconds from the first audio stream.

    Close the generator to stop early: that ends ffmpeg. A sample that is not a
    number, or is infinite, becomes silence. Raises DecodeError at the end if ffmpeg
    failed, so blocks are only good once the generator is exhausted.
    """
    block_bytes = min(BLOCK_SECONDS * sample_rate, _MAX_BLOCK_SAMPLES) * _SAMPLE.itemsize
    samples = 0
    with subprocess.Popen(  # noqa: S603 - a list, and the path has a file: prefix
        _command(path, sample_rate),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        assert process.stdout is not None and process.stderr is not None  # noqa: S101
        messages = _Messages(process.stderr)
        try:
            while data := process.stdout.read(block_bytes):
                block = np.frombuffer(data, _SAMPLE, count=len(data) // _SAMPLE.itemsize)
                samples += len(block)
                yield np.where(np.isfinite(block), block, np.float32(0))
            code = process.wait()
        finally:
            process.kill()  # does nothing if it has ended
            process.wait()
            messages.join()  # before the pipe is closed

    text = messages.text()
    if code != 0:
        raise DecodeError(text or f"ffmpeg ended with code {code}")
    if samples == 0:
        raise DecodeError(f"no audio: {text}" if text else "no audio")
    # ffmpeg ends with 0 after a read error or a file cut in half, and says so only in
    # its messages. It also has messages about junk around sound that is complete.
    if text:
        seconds = samples / sample_rate
        length = _length_in_header(path)
        if length is None or seconds < _COMPLETE * length:
            whole = f"{length:.1f}" if length else "an unknown number of"
            raise DecodeError(f"incomplete: {seconds:.1f} of {whole} seconds decoded: {text}")
