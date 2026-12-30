"""Names in a station's stream."""

import random

import pytest

from fig.radio.icy import Splitter, Title, read_title
from tests.radio.station import with_names

SOUND = random.Random(1).randbytes(1000)


def split(stream: bytes, every: int | None, sizes: int | None = None) -> list[bytes | Title]:
    """What comes out, with the sound between two names in one piece."""
    splitter = Splitter(every)
    out: list[bytes | Title] = []
    step = sizes or len(stream)
    for at in range(0, len(stream), step):
        for part in splitter.split(stream[at : at + step]):
            if isinstance(part, bytes) and out and isinstance(out[-1], bytes):
                out[-1] += part
            else:
                out.append(part)
    return out


@pytest.mark.parametrize("size", [1, 2, 3, 7, 16, 17, 101, None])
def test_names_are_taken_out_wherever_a_chunk_ends(size: int | None) -> None:
    long = "Émile " * 40
    stream = with_names(SOUND, 100, b"StreamTitle='First';", b"", f"StreamTitle='{long}';".encode())
    assert split(stream, 100, size) == [
        SOUND[:100],
        Title("First"),
        SOUND[100:300],
        Title(long.strip()),
        SOUND[300:],
    ]


def test_a_stream_without_names_is_left_alone() -> None:
    assert split(SOUND, None, 7) == [SOUND]


@pytest.mark.parametrize(
    ("block", "title"),
    [
        (b"StreamTitle='It's a title';", "It's a title"),
        (b"StreamTitle='It's a title';StreamUrl='http://radio.example.com/';", "It's a title"),
        (b"StreamUrl='x';StreamTitle='Rock 'n' Roll';", "Rock 'n' Roll"),
        (b"StreamTitle='One; two';", "One; two"),
        (b"StreamTitle='Quoted ';' inside';", "Quoted ';' inside"),
        (b"StreamTitle='No semicolon'", "No semicolon"),
        (b"StreamTitle='Cut off in the mid", "Cut off in the mid"),
        (b"streamtitle='Small letters';", "Small letters"),
        ("StreamTitle='Žluťoučký';".encode(), "Žluťoučký"),
        ("StreamTitle='Café “Sam”';".encode("cp1252"), "Café “Sam”"),
        (b"StreamTitle='Two\r\nlines\x07';", "Twolines"),
        (b"StreamTitle='" + b"x" * 300 + b"';", "x" * 255),
    ],
)
def test_a_title(block: bytes, title: str) -> None:
    padded = block.ljust(-(-len(block) // 16) * 16, b"\0")
    assert read_title(padded) == Title(title)


def test_an_empty_title_is_not_the_same_as_none() -> None:
    assert read_title(b"StreamTitle='';\0") == Title(None)
    assert read_title(b"StreamUrl='http://radio.example.com/';") is None
