"""Decide if a browser gets the original file or a converted one."""

from collections.abc import Collection
from typing import Literal

Quality = Literal["auto", "original", "smaller"]
Stream = Literal["original", "aac-160"]

# `smaller` keeps a lossy original up to this bitrate, in kbit/s.
SMALL_ENOUGH = 192

AAC_MIME = "audio/mp4"

# The codec names of fig.library.tags. A codec in neither set is always converted.
LOSSY = frozenset(
    {
        "aac", "ac3", "asf", "eac3", "mp1", "mp2", "mp3", "musepack", "oggspeex", "opus",
        "vorbis",
    }
)  # fmt: skip
LOSSLESS = frozenset(
    {
        "aiff", "alac", "dsdiff", "dsf", "flac", "monkeysaudio", "tak", "trueaudio", "wav",
        "wavpack",
    }
)  # fmt: skip

# Containers that hold several codecs name the type. For the rest, the codec does.
_CONTAINER_MIMES = {"mp4": "audio/mp4", "ogg": "audio/ogg"}
_CODEC_MIMES = {
    "aac": "audio/aac",
    "ac3": "audio/ac3",
    "aiff": "audio/aiff",
    "asf": "audio/x-ms-wma",
    "eac3": "audio/eac3",
    "flac": "audio/flac",
    "monkeysaudio": "audio/x-ape",
    "mp1": "audio/mpeg",
    "mp2": "audio/mpeg",
    "mp3": "audio/mpeg",
    "musepack": "audio/x-musepack",
    "trueaudio": "audio/x-tta",
    "wav": "audio/wav",
    "wavpack": "audio/x-wavpack",
}


def choose_stream(
    codec: str,
    bitrate: int | None,
    playable: Collection[str],
    quality: Quality,
    via_tunnel: bool,
) -> Stream:
    """`bitrate` is in kbit/s, and a lossy file without one is taken to be large."""
    if codec not in playable or codec not in LOSSY | LOSSLESS:
        return "aac-160"
    if quality == "auto":
        quality = "smaller" if via_tunnel else "original"
    if quality == "original":
        return "original"
    small = codec in LOSSY and bitrate is not None and 0 < bitrate <= SMALL_ENOUGH
    return "original" if small else "aac-160"


def original_mime(codec: str, container: str) -> str:
    """From what the tag reader found in the file, never from its name."""
    fallback = _CODEC_MIMES.get(codec, "application/octet-stream")
    return _CONTAINER_MIMES.get(container, fallback)
