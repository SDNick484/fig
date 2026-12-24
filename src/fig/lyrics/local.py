"""Lyrics that are in the library: in the song's tags, and in files beside it.

Nothing is cached, so that a new file shows at once. Everything here blocks, and
nothing outside the library root is read, also through links.
"""

import codecs
import os
import stat
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from fig.library.tags import UnreadableFile, read_embedded_lyrics
from fig.lyrics.lrc import Words, timed_words, untimed_words

MAX_FILE_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class LocalLyrics(Words):
    source: str = ""  # "tag", "lrc file", or "text file"


def find_local(root: Path, path: str) -> LocalLyrics | None:
    """The best local lyrics of the track at `path`, which is relative to `root`.

    Synced from the tag, then from the .lrc, then plain from the tag, from a .lrc
    without timestamps, and from the .txt.
    """
    try:
        root = root.resolve()
    except (OSError, RuntimeError):
        return None
    audio = _inside(root, root / path)
    tags = [] if audio is None else _tag_texts(audio)
    if found := _first(tags, timed_words, "tag"):
        return found

    name = PurePosixPath(path)
    beside = _beside(root, root / name.parent, name.stem)
    lrc = _texts(beside[".lrc"])
    return (
        _first(lrc, timed_words, "lrc file")
        or _first(tags, untimed_words, "tag")
        or _first(lrc, untimed_words, "lrc file")
        or _first(_texts(beside[".txt"]), untimed_words, "text file")
    )


def _first(
    texts: Iterable[str], read: Callable[[str], Words | None], source: str
) -> LocalLyrics | None:
    for text in texts:
        if words := read(text):
            return LocalLyrics(words.plain, words.lines, source)
    return None


def _inside(root: Path, path: Path) -> Path | None:
    """Where `path` really is, or None when that is not inside `root`."""
    try:
        real = path.resolve()
    except (OSError, RuntimeError, ValueError):  # a loop of links, or a bad name
        return None
    return real if real.is_relative_to(root) else None


def _tag_texts(audio: Path) -> list[str]:
    try:
        return read_embedded_lyrics(audio)
    except UnreadableFile:
        return []


def _beside(root: Path, folder: Path, stem: str) -> dict[str, list[Path]]:
    """The .lrc and .txt files named like the song, in any case.

    The folder is listed once. A name in the song's own case comes first.
    """
    found: dict[str, list[str]] = {".lrc": [], ".txt": []}
    real = _inside(root, folder)
    if real is not None:
        try:
            with os.scandir(real) as entries:
                for entry in entries:
                    base, extension = os.path.splitext(entry.name)
                    if extension.lower() in found and base.casefold() == stem.casefold():
                        found[extension.lower()].append(entry.name)
        except OSError:
            pass
    result: dict[str, list[Path]] = {}
    for extension, names in found.items():
        names.sort(key=lambda name: (os.path.splitext(name)[0] != stem, name))
        files = (_inside(root, folder / name) for name in names)
        result[extension] = [file for file in files if file is not None]
    return result


def _texts(files: list[Path]) -> list[str]:
    return [text for text in map(_read_text, files) if text is not None]


def _without_waiting(path: str, flags: int) -> int:
    """So that opening a pipe that has this name does not wait for a writer."""
    return os.open(path, flags | os.O_NONBLOCK)


def _read_text(path: Path) -> str | None:
    """The text of a small regular file, or None."""
    try:
        with open(path, "rb", opener=_without_waiting) as file:
            if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
                return None
            data = file.read(MAX_FILE_BYTES + 1)
    except OSError:
        return None
    return None if len(data) > MAX_FILE_BYTES else _decode(data)


def _decode(data: bytes) -> str:
    """UTF-16 with a byte order mark, else UTF-8, else Latin-1. NULs are removed."""
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        text = data.decode("utf-16", "replace")
    else:
        data = data.removeprefix(codecs.BOM_UTF8)
        try:
            text = data.decode("utf-8")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
    return text.replace("\x00", "")
