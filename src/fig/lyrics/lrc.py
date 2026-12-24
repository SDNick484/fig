# The LRC parser is ported from Strawberry, src/utilities/lrcutils.cpp,
# commit 2bc1a0c94 (ParseLRC).
#
# Strawberry Music Player
# Copyright 2026, Jonas Kvinge <jonas@jkvinge.net>
#
# Strawberry is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# Strawberry is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with Strawberry.  If not, see <http://www.gnu.org/licenses/>.
"""Timed lyrics in the LRC format, and the words of any lyrics text."""

import re
from dataclasses import dataclass

# A line may start with several timestamps, which whitespace may separate.
_TIMESTAMP = re.compile(r"\[(\d+):(\d{1,2})(?:[.:](\d{1,3}))?\]\s*", re.ASCII)
# The times of single words in "enhanced" LRC, such as <00:12.34>.
_WORD_TIME = re.compile(r"<\d+:\d{1,2}(?:[.:]\d{1,3})?>", re.ASCII)
_OFFSET = re.compile(r"\[offset:\s*([+-]?)0*(\d{1,10})\s*\]", re.ASCII | re.IGNORECASE)
_METADATA = re.compile(r"\[[A-Za-z#]+:[^\]]*\]")
# For text that is shown as it is, only the known tags, so that "[Chorus: all]" stays.
_KNOWN_METADATA = re.compile(
    r"\[(?:#|al|ar|au|by|id|la|length|lr|offset|re|ti|tool|ve):[^\]]*\]", re.IGNORECASE
)
_LINE_BREAK = re.compile(r"\r\n|\n|\r")

# Times are limited to 32-bit milliseconds, as in ID3v2 SYLT.
_MAX_TIME = 2**32 - 1
# A line with several timestamps is repeated for each. This limits how much that may
# grow the text, so that a crafted file cannot exhaust memory.
_MAX_EXPANSION = 1024 * 1024


@dataclass(frozen=True, slots=True)
class LrcLine:
    ms: int
    text: str


def _without_word_times(text: str) -> str:
    text, removed = _WORD_TIME.subn("", text)
    return " ".join(text.split()) if removed else text.strip()


def parse_lrc(text: str) -> list[LrcLine] | None:
    """The lines sorted by time, or None when the text cannot be used as LRC.

    That is when no line has a timestamp, and also, as in Strawberry, when a line
    without one is neither blank nor a metadata tag, or a time is out of range.
    """
    max_size = len(text) + _MAX_EXPANSION
    size = 0
    offset = 0
    entries: list[tuple[int, str]] = []
    for line in _LINE_BREAK.split(text):
        start = 0
        while start < len(line) and (line[start].isspace() or line[start] == "\ufeff"):
            start += 1
        times: list[int] = []
        # Matched in place: cutting each timestamp off a very long line is quadratic.
        while match := _TIMESTAMP.match(line, start):
            minutes, seconds, fraction = match[1].lstrip("0"), int(match[2]), match[3] or ""
            if len(minutes) > 5 or seconds >= 60:
                return None
            time = int(minutes or 0) * 60_000 + seconds * 1000 + int(fraction.ljust(3, "0"))
            if time > _MAX_TIME:
                return None
            times.append(time)
            start = match.end()
        rest = line[start:].strip()
        if not times:
            if not rest:
                continue
            # By name first, so that a malformed offset is not skipped as metadata.
            if rest.lower().startswith("[offset:"):
                found = _OFFSET.fullmatch(rest)
                if found is None or int(found[2]) > _MAX_TIME:
                    return None
                offset = int(found[1] + found[2])
                continue
            if _METADATA.fullmatch(rest):
                continue
            return None
        rest = _without_word_times(rest)
        size += len(rest) * len(times)
        if size > max_size:
            return None
        entries.extend((time, rest) for time in times)

    # A positive offset makes the lyrics appear sooner. A line moved before the
    # start of the track is shown at the start. The sort is stable.
    lines = [LrcLine(max(time - offset, 0), words) for time, words in entries]
    if not lines or any(line.ms > _MAX_TIME for line in lines):
        return None
    return sorted(lines, key=lambda line: line.ms)


def plain_words(text: str) -> str:
    """The text without timestamps and LRC metadata tags, or "" when that is all it is."""
    kept = []
    for line in _LINE_BREAK.split(text.replace("\x00", "").replace("\ufeff", "")):
        start = len(line) - len(line.lstrip())
        stamped = False
        while match := _TIMESTAMP.match(line, start):
            start, stamped = match.end(), True
        rest = line[start:] if stamped else line
        if not _KNOWN_METADATA.fullmatch(rest.strip()):
            kept.append(_without_word_times(rest) if stamped else _WORD_TIME.sub("", rest).rstrip())
    return "\n".join(kept).strip()


@dataclass(frozen=True, slots=True)
class Words:
    """Lyrics as they are shown. `lines` is None when they are not timed."""

    plain: str
    lines: list[LrcLine] | None = None


def timed_words(text: str) -> Words | None:
    """The text as timed lyrics, or None if it is not LRC or its lines are all empty."""
    lines = parse_lrc(text)
    if lines is None or not any(line.text for line in lines):
        return None
    return Words("\n".join(line.text for line in lines), lines)


def untimed_words(text: str) -> Words | None:
    plain = plain_words(text)
    return Words(plain) if plain else None
