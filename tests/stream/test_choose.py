from itertools import product
from pathlib import Path

import pytest

from fig.library.tags import _CODECS, _LOSSLESS, read_tags
from fig.stream.choose import LOSSLESS, LOSSY, Quality, choose_stream, original_mime
from tests.stream import conftest as files

QUALITIES: list[Quality] = ["auto", "original", "smaller"]
BITRATES = [None, 0, 128, 192, 193, 320]


@pytest.mark.parametrize("quality", QUALITIES)
@pytest.mark.parametrize("via_tunnel", [False, True])
@pytest.mark.parametrize("codec", sorted(LOSSY | LOSSLESS))
def test_every_combination(codec: str, via_tunnel: bool, quality: Quality) -> None:
    wants_small = {"auto": via_tunnel, "original": False, "smaller": True}[quality]
    for bitrate, others in product(BITRATES, [[], ["mp3", "flac", "aac"]]):
        without = [other for other in others if other != codec]
        assert choose_stream(codec, bitrate, without, quality, via_tunnel) == "aac-160"

        small = codec in LOSSY and bitrate in (128, 192)
        expected = "original" if small or not wants_small else "aac-160"
        assert choose_stream(codec, bitrate, [*others, codec], quality, via_tunnel) == expected


@pytest.mark.parametrize("codec", ["", "newcodec", "MP3"])
def test_an_unknown_codec_is_always_converted(codec: str) -> None:
    for quality in QUALITIES:
        assert choose_stream(codec, 128, [codec, "mp3"], quality, False) == "aac-160"


def test_the_codec_names_are_those_of_the_tag_reader() -> None:
    assert set(_CODECS.values()) <= LOSSY | LOSSLESS
    assert _LOSSLESS <= LOSSLESS
    assert not LOSSY & LOSSLESS


@pytest.mark.parametrize(
    ("name", "mime"),
    [
        (files.MP3, "audio/mpeg"),
        (files.FLAC, "audio/flac"),
        (files.OGG, "audio/ogg"),
        (files.OPUS, "audio/ogg"),
        (files.AAC, "audio/mp4"),
        (files.ALAC, "audio/mp4"),
        (files.WAV, "audio/wav"),
    ],
)
def test_type_of_an_original(library: Path, name: str, mime: str) -> None:
    tags = read_tags(library / name)
    assert tags.codec in LOSSY | LOSSLESS
    assert original_mime(tags.codec, tags.container) == mime


def test_type_depends_on_the_container_where_it_holds_several_codecs() -> None:
    assert original_mime("aac", "aac") == "audio/aac"
    assert original_mime("flac", "ogg") == "audio/ogg"
    assert original_mime("newcodec", "new") == "application/octet-stream"
