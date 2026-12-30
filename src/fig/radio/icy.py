"""Take the songs' names out of a station's stream.

A station that is asked for names puts a block after every so many bytes of sound: one byte
with its length in units of 16, and then a text such as `StreamTitle='...';`. Most blocks
are empty, which means that nothing changed. Neither the blocks nor what is between them
has anything to do with where a frame of sound or a chunk of the answer ends.
"""

import re
from collections.abc import Iterator
from dataclasses import dataclass

from fig.radio.fetch import clean_name

# Up to a quote that ends the text or that another field follows: a title may hold quotes.
_TITLE = re.compile(
    rb"StreamTitle='(.*?)(?:'\s*;?\s*\Z|';\s*[A-Za-z][A-Za-z0-9_-]*=|\Z)", re.DOTALL | re.IGNORECASE
)


@dataclass(frozen=True, slots=True)
class Title:
    """The name of what follows. None where the station sent an empty one."""

    text: str | None


def read_title(block: bytes) -> Title | None:
    """The name in a block, or None if the block has no such field."""
    match = _TITLE.search(block.rstrip(b"\0"))
    return Title(clean_name(match[1]) or None) if match else None


class Splitter:
    """Tells sound from names. `every` is the station's icy-metaint, None if it sends no names."""

    def __init__(self, every: int | None) -> None:
        self._every = every
        self._sound_left = every or 0  # until the next block
        self._block_left = 0  # of the block that has begun
        self._block = bytearray()

    def split(self, chunk: bytes) -> Iterator[bytes | Title]:
        """The sound of a chunk, and the names where they came."""
        if self._every is None:
            yield chunk
            return
        at = 0
        while at < len(chunk):
            if self._block_left:
                part = chunk[at : at + self._block_left]
                at += len(part)
                self._block += part
                self._block_left -= len(part)
                if not self._block_left:
                    title = read_title(bytes(self._block))
                    self._block.clear()
                    if title is not None:
                        yield title
            elif self._sound_left:
                part = chunk[at : at + self._sound_left]
                at += len(part)
                self._sound_left -= len(part)
                yield part
            else:
                self._block_left = chunk[at] * 16
                self._sound_left = self._every
                at += 1
