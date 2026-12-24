"""Read one audio file's tags, technical properties, cover, and lyrics, with mutagen.

Every kind of tag (ID3, Vorbis comments, APEv2, MP4 atoms, and ASF attributes) is
first turned into one mapping from a field name to its values, and everything
after that is the same for all of them. Files are only ever opened for reading.
Tag names for MusicBrainz data are the ones MusicBrainz Picard writes.
"""

import base64
import math
import re
import stat
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, BinaryIO

import mutagen
from mutagen._vorbis import VCommentDict
from mutagen.aac import AAC
from mutagen.apev2 import APEv2, APEv2File
from mutagen.asf import ASF, ASFTags
from mutagen.flac import Picture
from mutagen.id3 import ID3, TCON, ID3FileType, ID3Tags, PictureType
from mutagen.monkeysaudio import MonkeysAudio
from mutagen.mp3 import MP3
from mutagen.mp4 import MP4, AtomDataType, MP4FreeForm, MP4Tags
from mutagen.musepack import Musepack
from mutagen.tak import TAK
from mutagen.wavpack import WavPack

from fig.library.types import FileTags

# What mutagen can read and ffmpeg can decode.
AUDIO_EXTENSIONS: frozenset[str] = frozenset(
    {
        ".aac", ".ac3", ".aif", ".aifc", ".aiff", ".ape", ".dff", ".dsf", ".eac3",
        ".flac", ".m4a", ".m4b", ".m4r", ".mp+", ".mp2", ".mp3", ".mpc", ".oga",
        ".ogg", ".opus", ".spx", ".tak", ".tta", ".wav", ".wma", ".wv",
    }
)  # fmt: skip


class UnreadableFile(Exception):
    """The file is not readable audio. The message is short and holds no path."""


# --- Opening -----------------------------------------------------------------

# Formats tagged with APEv2, where one broken text item makes mutagen refuse the
# whole file. Their stream is still read, without the tags.
_APE_FORMATS: dict[str, Any] = {
    ".ape": MonkeysAudio,
    ".mpc": Musepack,
    ".mp+": Musepack,
    ".tak": TAK,
    ".wv": WavPack,
}


@dataclass
class _Audio:
    kind: Any  # the mutagen FileType
    info: Any
    tags: Any  # None, or one of mutagen's tag objects
    size: int
    pictures: tuple[Any, ...] = ()  # FLAC keeps these outside its tags


@contextmanager
def _open(path: Path) -> Iterator[_Audio]:
    """Parse the file, and turn every failure into UnreadableFile."""
    try:
        status = path.stat()
        if not stat.S_ISREG(status.st_mode):
            raise UnreadableFile("not a regular file")
        if status.st_size == 0:
            raise UnreadableFile("empty file")
        with path.open("rb") as file:
            yield _parse(file, path.suffix.lower(), status.st_size)
    except UnreadableFile:
        raise
    except FileNotFoundError as error:
        raise UnreadableFile("file not found") from error
    except PermissionError as error:
        raise UnreadableFile("permission denied") from error
    except OSError as error:
        raise UnreadableFile(error.strerror or "read error") from error
    except Exception as error:  # a damaged file can make a parser raise anything
        raise UnreadableFile("damaged audio file") from error


class _Nameless:
    """A file without its name, so that mutagen goes by the content alone."""

    def __init__(self, file: BinaryIO) -> None:
        self.read, self.seek, self.tell = file.read, file.seek, file.tell


def _parse(file: BinaryIO, suffix: str, size: int) -> _Audio:
    try:
        audio: Any = mutagen.File(file)
    except mutagen.MutagenError:
        file.seek(0)
        if suffix in _APE_FORMATS:
            kind = _APE_FORMATS[suffix]
            return _Audio(kind, kind._Info(file), None, size)
        # The name misled mutagen. It takes an ID3 header on AAC for MP3, and trusts
        # ".mp3" over the first bytes of another format.
        audio = AAC(file) if suffix == ".aac" else mutagen.File(_Nameless(file))
    # The two bare classes are tags on a stream that mutagen does not know.
    if audio is None or type(audio) in (APEv2File, ID3FileType):
        raise UnreadableFile("not a known audio format")
    tags = audio.tags
    if tags is None and not isinstance(audio, MP4 | ASF):
        tags = _other_tags(file)
    # A "sketchy" MP3 has no run of frames. Without tags either, it is some other file.
    info: Any = audio.info
    if isinstance(audio, MP3) and info.sketchy and tags is None:
        raise UnreadableFile("not a known audio format")
    return _Audio(type(audio), audio.info, tags, size, tuple(getattr(audio, "pictures", ())))


def _other_tags(file: BinaryIO) -> Any:
    """ID3 or APEv2 tags on a format that mutagen does not read them from, or None."""
    for loader in (ID3, APEv2):
        try:
            file.seek(0)
            return loader(file)
        except Exception:  # noqa: S112 - no such tag, or a broken one
            continue
    return None


# --- Text --------------------------------------------------------------------


def _clean(value: str) -> str:
    """Without NULs and surrounding blanks, and safe to store as UTF-8."""
    return value.replace("\x00", "").encode("utf-8", "replace").decode("utf-8").strip()


Fields = dict[str, list[str]]

# For each field, the keys that may hold it. The first one with a value wins.
_VORBIS_KEYS: dict[str, tuple[str, ...]] = {  # also APEv2, whose keys ignore case
    "title": ("title",),
    "titlesort": ("titlesort",),
    "artist": ("artist",),
    "artistsort": ("artistsort",),
    "album": ("album",),
    "albumsort": ("albumsort",),
    "albumartist": ("albumartist", "album artist", "album_artist"),
    "albumartistsort": ("albumartistsort",),
    "composer": ("composer",),
    "composersort": ("composersort",),
    "genre": ("genre",),
    "comment": ("comment", "description"),
    "tracknumber": ("tracknumber", "track"),
    "discnumber": ("discnumber", "disc"),
    "date": ("date", "year"),
    "originaldate": ("originaldate",),
    "originalyear": ("originalyear",),
    "compilation": ("compilation",),
    "mb_artist": ("musicbrainz_artistid",),
    "mb_albumartist": ("musicbrainz_albumartistid",),
    "mb_release": ("musicbrainz_albumid",),
    "mb_releasegroup": ("musicbrainz_releasegroupid",),
    # Picard calls the recording id "track id".
    "mb_recording": ("musicbrainz_trackid", "musicbrainz_recordingid"),
    "syncedlyrics": ("syncedlyrics",),
    "lyrics": ("lyrics",),
    "unsyncedlyrics": ("unsyncedlyrics",),
}

_FREEFORM = "----:com.apple.itunes:"
_MP4_KEYS: dict[str, tuple[str, ...]] = {  # lower case: freeform names vary in case
    "title": ("\xa9nam",),
    "titlesort": ("sonm",),
    "artist": ("\xa9art",),
    "artistsort": ("soar",),
    "album": ("\xa9alb",),
    "albumsort": ("soal",),
    "albumartist": ("aart",),
    "albumartistsort": ("soaa",),
    "composer": ("\xa9wrt",),
    "composersort": ("soco",),
    "genre": ("\xa9gen",),
    "comment": ("\xa9cmt",),
    "tracknumber": ("trkn",),
    "discnumber": ("disk",),
    "date": ("\xa9day",),
    "originaldate": (_FREEFORM + "originaldate",),
    "originalyear": (_FREEFORM + "originalyear",),
    "compilation": ("cpil",),
    "mb_artist": (_FREEFORM + "musicbrainz artist id",),
    "mb_albumartist": (_FREEFORM + "musicbrainz album artist id",),
    "mb_release": (_FREEFORM + "musicbrainz album id",),
    "mb_releasegroup": (_FREEFORM + "musicbrainz release group id",),
    "mb_recording": (_FREEFORM + "musicbrainz track id",),
    "syncedlyrics": (_FREEFORM + "syncedlyrics",),
    "lyrics": ("\xa9lyr", _FREEFORM + "lyrics"),
    "unsyncedlyrics": (_FREEFORM + "unsyncedlyrics",),
}

_ASF_KEYS: dict[str, tuple[str, ...]] = {
    "title": ("title",),
    "titlesort": ("wm/titlesortorder",),
    "artist": ("author",),
    "artistsort": ("wm/artistsortorder",),
    "album": ("wm/albumtitle",),
    "albumsort": ("wm/albumsortorder",),
    "albumartist": ("wm/albumartist",),
    "albumartistsort": ("wm/albumartistsortorder",),
    "composer": ("wm/composer",),
    "composersort": ("wm/composersortorder",),
    "genre": ("wm/genre",),
    "comment": ("description",),
    "tracknumber": ("wm/tracknumber",),
    "discnumber": ("wm/partofset",),
    "date": ("wm/year",),
    "originaldate": ("wm/originalreleasetime",),
    "originalyear": ("wm/originalreleaseyear",),
    "compilation": ("wm/iscompilation",),
    "mb_artist": ("musicbrainz/artist id",),
    "mb_albumartist": ("musicbrainz/album artist id",),
    "mb_release": ("musicbrainz/album id",),
    "mb_releasegroup": ("musicbrainz/release group id",),
    "mb_recording": ("musicbrainz/track id",),
    "syncedlyrics": ("wm/lyrics_synchronised",),
    "lyrics": ("wm/lyrics",),
}

_ID3_FRAMES: dict[str, tuple[str, ...]] = {
    "title": ("TIT2",),
    "titlesort": ("TSOT",),
    "artist": ("TPE1",),
    "artistsort": ("TSOP",),
    "album": ("TALB",),
    "albumsort": ("TSOA",),
    "albumartist": ("TPE2",),
    "albumartistsort": ("TSO2", "TXXX:albumartistsort"),
    "composer": ("TCOM",),
    "composersort": ("TSOC", "TXXX:composersort"),
    "tracknumber": ("TRCK",),
    "discnumber": ("TPOS",),
    "date": ("TDRC", "TYER"),
    "originaldate": ("TDOR", "TORY", "TXXX:originaldate"),
    "originalyear": ("TXXX:originalyear",),
    "compilation": ("TCMP", "TXXX:compilation"),
    "mb_artist": ("TXXX:musicbrainz artist id",),
    "mb_albumartist": ("TXXX:musicbrainz album artist id",),
    "mb_release": ("TXXX:musicbrainz album id",),
    "mb_releasegroup": ("TXXX:musicbrainz release group id",),
    "mb_recording": ("TXXX:musicbrainz track id",),  # after UFID, which Picard writes
    "syncedlyrics": ("TXXX:syncedlyrics",),
    "lyrics": ("TXXX:lyrics",),
    "unsyncedlyrics": ("TXXX:unsyncedlyrics",),
}


def _pick(values: Mapping[str, list[str]], keys: dict[str, tuple[str, ...]]) -> Fields:
    fields: Fields = {}
    for field, names in keys.items():
        for name in names:
            cleaned = [text for text in map(_clean, values.get(name.lower(), [])) if text]
            if cleaned:
                fields[field] = cleaned
                break
    return fields


def _fields(tags: Any) -> Fields:
    if tags is None:
        return {}
    if isinstance(tags, ID3Tags):
        return _id3_fields(tags)
    if isinstance(tags, MP4Tags):
        return _pick(_mp4_values(tags), _MP4_KEYS)
    if isinstance(tags, ASFTags):
        return _pick(_asf_values(tags), _ASF_KEYS)
    if isinstance(tags, APEv2):
        # Text items only: binary ones are pictures. A value may hold several, NUL apart.
        values = {
            key.lower(): list(value) for key, value in tags.items() if isinstance(value.value, str)
        }
        return _pick(values, _VORBIS_KEYS)
    if isinstance(tags, VCommentDict):
        values = {}
        for key, value in tags:
            values.setdefault(key.lower(), []).append(value)
        return _pick(values, _VORBIS_KEYS)
    return {}


def _mp4_text(value: object) -> str:
    if isinstance(value, MP4FreeForm):
        utf16 = value.dataformat == AtomDataType.UTF16
        return bytes(value).decode("utf-16-be" if utf16 else "utf-8", "replace")
    if isinstance(value, tuple):  # trkn and disk: (number, total)
        return str(value[0]) if value and value[0] else ""
    return str(value)


def _mp4_values(tags: MP4Tags) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for key, value in tags.items():
        if key == "covr":
            continue
        items = value if isinstance(value, list) else [value]  # cpil is a bare bool
        values[key.lower()] = [_mp4_text(item) for item in items]
    return values


def _asf_values(tags: ASFTags) -> dict[str, list[str]]:
    values: dict[str, list[str]] = {}
    for key, attribute in tags:
        if not isinstance(attribute.value, bytes):
            values.setdefault(key.lower(), []).append(str(attribute.value))
    return values


def _id3_fields(tags: ID3Tags) -> Fields:
    values: dict[str, list[str]] = {}
    comments: list[tuple[bool, str]] = []
    genres: list[str] = []
    # ID3v2.3 has one string for all genres, with slashes between them.
    version = getattr(tags, "version", (2, 4, 0))
    slashes = version[0] == 2 and version[1] < 4
    for frame in tags.values():
        name = frame.FrameID
        if name == "TXXX":
            values[f"txxx:{frame.desc.lower()}"] = [str(text) for text in frame.text]
        elif name == "COMM":
            if not frame.desc.startswith("iTun"):  # iTunes keeps numbers in comments
                comments.extend((bool(frame.desc), str(text)) for text in frame.text)
        elif name == "TCON":
            for text in frame.text:
                for part in text.split("/") if slashes else [text]:
                    genres.extend(TCON(encoding=3, text=[part]).genres)
        elif name.startswith("T") and hasattr(frame, "text"):  # not the credit lists
            values[name.lower()] = [str(text) for text in frame.text]
    fields = _pick(values, _ID3_FRAMES)
    for field, found in (
        ("genre", genres),
        ("comment", [text for _, text in sorted(comments, key=lambda item: item[0])]),
    ):
        cleaned = [text for text in map(_clean, found) if text]
        if cleaned:
            fields[field] = cleaned
    ufid = tags.get("UFID:http://musicbrainz.org")
    if ufid is not None:
        fields["mb_recording"] = [_clean(ufid.data.decode("ascii", "replace"))]
    return fields


# --- Values ------------------------------------------------------------------

_NUMBER = re.compile(r"\s*(\d{1,6})\s*(?:/.*)?", re.DOTALL)
_YEAR = re.compile(r"(\d{4})(?!\d)")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def _first(fields: Fields, name: str) -> str:
    return fields.get(name, [""])[0]


def _all(fields: Fields, name: str) -> str:
    return ", ".join(fields.get(name, []))


def _number(text: str) -> int | None:
    """The 3 of "3" or "3/12". Zero means unknown."""
    match = _NUMBER.fullmatch(text)
    return (int(match[1]) or None) if match else None


def _year(*texts: str) -> int | None:
    """The year that starts the first text that has one, as in "1997-05-21"."""
    for text in texts:
        match = _YEAR.match(text)
        if match and int(match[1]):
            return int(match[1])
    return None


def _mbid(text: str) -> str:
    """The first of the ids in `text`, if it is a well-formed UUID."""
    first = re.split(r"[\s/;,]+", text.lower(), maxsplit=1)[0]
    return first if _UUID.fullmatch(first) else ""


# --- Technical properties ----------------------------------------------------

# mutagen class name to container, where they differ.
_CONTAINERS = {
    "dsdiff": "dff",
    "monkeysaudio": "ape",
    "musepack": "mpc",
    "oggflac": "ogg",
    "oggopus": "ogg",
    "oggspeex": "ogg",
    "oggtheora": "ogg",
    "oggvorbis": "ogg",
    "trueaudio": "tta",
    "wavpack": "wv",
    "wave": "wav",
}
_CODECS = {"oggflac": "flac", "oggopus": "opus", "oggvorbis": "vorbis", "wave": "wav"}
_LOSSLESS = {"alac", "aiff", "dsdiff", "dsf", "flac", "monkeysaudio", "tak", "wav", "wavpack"}


def _mp4_codec(codec: str) -> str:
    """The codec of an MP4 sample entry, such as "mp4a.40.2" or "alac"."""
    codec = codec.lower()
    if codec in ("mp4a.69", "mp4a.6b", "mp4a.40.34"):
        return "mp3"
    if codec.startswith("mp4a"):
        return "aac"
    return {"ac-3": "ac3", "ec-3": "eac3"}.get(codec, codec or "mp4")


def _codec(audio: _Audio) -> str:
    name = audio.kind.__name__.lower()
    if issubclass(audio.kind, MP4):
        return _mp4_codec(audio.info.codec)
    if issubclass(audio.kind, MP3) and audio.info.layer != 3:
        return f"mp{audio.info.layer}"  # a browser that plays MP3 may not play these
    if name == "ac3" and audio.info.codec == "ec-3":
        return "eac3"
    return _CODECS.get(name, name)


def _positive(value: object) -> int | None:
    if isinstance(value, int | float) and math.isfinite(value) and value > 0:
        return round(value)
    return None


@dataclass(frozen=True)
class _Technical:
    length_ms: int | None
    codec: str
    container: str
    bitrate: int | None  # kbit/s
    sample_rate: int | None
    bit_depth: int | None
    channels: int | None


def _technical(audio: _Audio) -> _Technical:
    info = audio.info
    codec = _codec(audio)
    name = audio.kind.__name__.lower()
    if issubclass(audio.kind, MP3):
        container = "mp3"
    elif issubclass(audio.kind, MP4):
        container = "mp4"
    elif issubclass(audio.kind, AAC):
        container = "aac"
    else:
        container = _CONTAINERS.get(name, name)
    length = getattr(info, "length", 0)
    bits_per_second = getattr(info, "bitrate", 0)
    if not bits_per_second and length and length > 0:
        bits_per_second = audio.size * 8 / length  # Opus, for one, states none
    return _Technical(
        length_ms=_positive(length * 1000),
        codec=codec,
        container=container,
        bitrate=_positive(bits_per_second / 1000),
        # Opus always decodes at 48 kHz, and mutagen states no rate for it.
        sample_rate=48000 if codec == "opus" else _positive(getattr(info, "sample_rate", 0)),
        bit_depth=_positive(getattr(info, "bits_per_sample", 0)) if codec in _LOSSLESS else None,
        channels=_positive(getattr(info, "channels", 0)),
    )


# --- Pictures ----------------------------------------------------------------


def _asf_picture(data: bytes) -> tuple[int, bytes]:
    """WM/Picture: type, size, MIME type, description (both UTF-16), then the image."""
    size = int.from_bytes(data[1:5], "little")
    position = 5
    for _ in range(2):
        while data[position : position + 2] not in (b"\x00\x00", b""):
            position += 2
        position += 2
    return data[0], data[position : position + size]


def _block_picture(value: str) -> tuple[int, bytes] | None:
    try:
        picture = Picture(base64.b64decode(value))
    except Exception:  # broken base64, or a broken block
        return None
    return picture.type, picture.data


def _pictures(audio: _Audio) -> Iterator[tuple[int, bytes]]:
    """Each embedded picture as (ID3 picture type, image)."""
    tags = audio.tags
    front = int(PictureType.COVER_FRONT)
    other = int(PictureType.OTHER)
    for picture in audio.pictures:
        yield picture.type, picture.data
    if isinstance(tags, ID3Tags):
        for frame in tags.getall("APIC"):
            yield int(frame.type), frame.data
    elif isinstance(tags, MP4Tags):
        for cover in tags.get("covr", []):
            yield front, bytes(cover)
    elif isinstance(tags, ASFTags):
        for key, attribute in tags:
            value = attribute.value
            if key == "WM/Picture" and isinstance(value, bytes) and len(value) > 5:
                yield _asf_picture(value)
    elif isinstance(tags, APEv2):
        for key, value in tags.items():
            if key.lower().startswith("cover art") and isinstance(value.value, bytes):
                # A file name, a NUL, and the image.
                kind = front if key.lower() == "cover art (front)" else other
                yield kind, value.value.partition(b"\x00")[2]
    elif isinstance(tags, VCommentDict):
        for key, value in tags:
            if key.lower() == "metadata_block_picture":
                block = _block_picture(value)
                if block:
                    yield block
            elif key.lower() == "coverart":  # the older way: the bare image
                try:
                    yield other, base64.b64decode(value)
                except ValueError:
                    continue


def _cover(audio: _Audio) -> bytes | None:
    """The front cover, or else the first picture."""
    first = None
    for kind, data in _pictures(audio):
        if data and kind == PictureType.COVER_FRONT:
            return data
        first = first or data or None
    return first


# --- Lyrics ------------------------------------------------------------------

_LRC_LINE = re.compile(r"^\s*\[\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?\]", re.MULTILINE)


def _lrc_time(milliseconds: int) -> str:
    minutes, rest = divmod(max(milliseconds, 0) // 10, 6000)
    return f"[{minutes:02d}:{rest // 100:02d}.{rest % 100:02d}]"


def _sylt_text(frame: Any) -> str:
    """A synchronized lyrics frame as LRC, or as plain text if not timed in milliseconds.

    The entries are lines, unless some begin with a newline. Then those mark
    where lines start, and the entries between them are words or syllables.
    """
    entries: list[tuple[str, int]] = list(frame.text)
    by_syllable = any(text.startswith("\n") for text, _ in entries[1:])
    lines: list[tuple[str, int]] = []
    for text, time in entries:
        if by_syllable and lines and not text.startswith("\n"):
            lines[-1] = (lines[-1][0] + text, lines[-1][1])
        else:
            lines.append((text, time))
    if frame.format != 2:
        return "\n".join(text.strip() for text, _ in lines)
    return "\n".join(f"{_lrc_time(time)}{text.strip()}" for text, time in lines)


def _lyrics(audio: _Audio) -> list[str]:
    fields = _fields(audio.tags)
    frames = audio.tags if isinstance(audio.tags, ID3Tags) else None
    found = [_sylt_text(f) for f in frames.getall("SYLT") if f.type in (0, 1)] if frames else []
    found += fields.get("syncedlyrics", [])
    found += fields.get("lyrics", [])
    if frames:
        found += [frame.text for frame in frames.getall("USLT")]
    found += fields.get("unsyncedlyrics", [])
    unique = dict.fromkeys(text for text in map(_clean, found) if text)
    # A stable sort: timed text first, otherwise in the order above.
    return sorted(unique, key=lambda text: _LRC_LINE.search(text) is None)


# --- Public ------------------------------------------------------------------


def read_tags(path: Path) -> FileTags:
    """The tags and technical properties of one file. Raises UnreadableFile."""
    with _open(path) as audio:
        fields = _fields(audio.tags)
        technical = _technical(audio)
        has_cover = _cover(audio) is not None
    artist = _all(fields, "artist")
    album_artist = _all(fields, "albumartist")
    genres = list(dict.fromkeys(fields.get("genre", [])))
    year = _year(*fields.get("date", []))
    original_year = _year(*fields.get("originaldate", []), *fields.get("originalyear", []))
    return FileTags(
        title=_first(fields, "title") or _clean(path.stem),
        title_sort=_first(fields, "titlesort"),
        artist=artist,
        artist_sort=_all(fields, "artistsort"),
        album=_first(fields, "album"),
        album_sort=_first(fields, "albumsort"),
        album_artist=album_artist,
        album_artist_sort=_all(fields, "albumartistsort"),
        composer=_all(fields, "composer"),
        composer_sort=_all(fields, "composersort"),
        genre=genres[0] if genres else "",
        genres="; ".join(genres),
        comment=_first(fields, "comment"),
        track_no=_number(_first(fields, "tracknumber")),
        disc_no=_number(_first(fields, "discnumber")),
        year=year,
        original_year=original_year,
        compilation_tag=_first(fields, "compilation").lower() in ("1", "true", "yes"),
        effective_album_artist=album_artist or artist,
        effective_original_year=year if original_year is None else original_year,
        length_ms=technical.length_ms,
        codec=technical.codec,
        container=technical.container,
        bitrate=technical.bitrate,
        sample_rate=technical.sample_rate,
        bit_depth=technical.bit_depth,
        channels=technical.channels,
        has_embedded_cover=has_cover,
        mb_artist_id=_mbid(_first(fields, "mb_artist")),
        mb_album_artist_id=_mbid(_first(fields, "mb_albumartist")),
        mb_release_id=_mbid(_first(fields, "mb_release")),
        mb_release_group_id=_mbid(_first(fields, "mb_releasegroup")),
        mb_recording_id=_mbid(_first(fields, "mb_recording")),
    )


def read_embedded_cover(path: Path) -> bytes | None:
    """The front cover in the file, or else its first picture. Raises UnreadableFile."""
    with _open(path) as audio:
        return _cover(audio)


def read_embedded_lyrics(path: Path) -> list[str]:
    """Every lyrics text in the file, timed (LRC) ones first. Raises UnreadableFile."""
    with _open(path) as audio:
        return _lyrics(audio)
