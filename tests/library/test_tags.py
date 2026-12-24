import base64
import contextlib
import os
import random
import shutil
import subprocess
from collections.abc import Callable
from dataclasses import asdict
from pathlib import Path

import mutagen
import pytest
from mutagen.aiff import AIFF
from mutagen.apev2 import APEv2, APEValue
from mutagen.asf import ASF, ASFByteArrayAttribute, ASFTags
from mutagen.flac import FLAC, Picture
from mutagen.id3 import (
    APIC,
    COMM,
    ID3,
    SYLT,
    TCMP,
    TCOM,
    TCON,
    TDOR,
    TDRC,
    TIPL,
    TIT2,
    TMCL,
    TORY,
    TPE1,
    TPOS,
    TRCK,
    TSO2,
    TSOA,
    TSOC,
    TSOP,
    TSOT,
    TXXX,
    UFID,
    USLT,
)
from mutagen.mp4 import MP4, AtomDataType, MP4Cover, MP4FreeForm, MP4Tags
from mutagen.oggopus import OggOpus
from mutagen.oggvorbis import OggVorbis
from mutagen.trueaudio import TrueAudio
from mutagen.wavpack import WavPack

from fig.library import tags
from fig.library.tags import (
    AUDIO_EXTENSIONS,
    UnreadableFile,
    read_embedded_cover,
    read_embedded_lyrics,
    read_tags,
)
from scripts.make_fixtures import FIXTURES, LRC, LYRICS, Fixture

UUIDS = [f"{n}{n}{n}{n}{n}{n}{n}{n}-{n * 4}-4{n * 3}-8{n * 3}-{n * 12}" for n in "abcde"]
MB_FIELDS = (
    "mb_artist_id",
    "mb_album_artist_id",
    "mb_release_id",
    "mb_release_group_id",
    "mb_recording_id",
)
MB_NAMES = ("Artist Id", "Album Artist Id", "Album Id", "Release Group Id", "Track Id")
MB_VORBIS = ("artistid", "albumartistid", "albumid", "releasegroupid", "trackid")

FRONT = b"\xff\xd8front"
BACK = b"\xff\xd8back"


def make_audio(path: Path, *arguments: str) -> Path:
    """Half a second of tone, in the format the name says."""
    subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i",
         "sine=sample_rate=44100", "-t", "0.5", "-ac", "2", "-map_metadata", "-1",
         *arguments, f"file:{path}"],
        check=True,
    )  # fmt: skip
    return path


def fixture_copy(library: Path, tmp_path: Path, codec: str) -> Path:
    """A private copy of a fixture of this codec, with its tags removed."""
    fixture = next(f for f in FIXTURES if f.codec == codec)
    source = library / fixture.path
    target = tmp_path / f"copy{source.suffix}"
    shutil.copyfile(source, target)
    audio = mutagen.File(target)
    if audio.tags is not None:
        audio.delete()
    if isinstance(audio, MP4):
        audio = MP4(target)
        if audio.tags is None:
            audio.add_tags()
            audio.save()
    return target


def mp3_with(library: Path, tmp_path: Path, *frames: object, version: int = 4) -> Path:
    path = tmp_path / "tagged.mp3"
    shutil.copyfile(library / "Loose/untagged.mp3", path)
    id3 = ID3()
    for frame in frames:
        id3.add(frame)
    id3.save(path, v2_version=version)
    return path


def flac_with(tmp_path: Path, **comments: str | list[str]) -> Path:
    path = make_audio(tmp_path / "tagged.flac")
    audio = FLAC(path)
    for key, value in comments.items():
        audio[key] = value
    audio.save()
    return path


# --- Every fixture -----------------------------------------------------------


@pytest.mark.parametrize("fixture", FIXTURES, ids=lambda f: f.path)
def test_reads_each_fixture(library: Path, fixture: Fixture) -> None:
    found = read_tags(library / fixture.path)
    assert found.title == (fixture.title or Path(fixture.path).stem)
    assert found.artist == fixture.artist
    assert found.album == fixture.album
    assert found.genre == found.genres == fixture.genre
    assert found.track_no == fixture.track_no
    assert found.year == fixture.year
    assert found.length_ms == pytest.approx(fixture.seconds * 1000, abs=50)
    assert found.codec == fixture.codec
    containers = {"vorbis": "ogg", "opus": "ogg", "aac": "mp4", "alac": "mp4"}
    assert found.container == containers.get(fixture.codec, fixture.codec)
    assert found.sample_rate == fixture.sample_rate
    assert found.channels == 2
    assert found.bitrate is not None and 1 < found.bitrate < 2000  # kbit/s
    lossless = fixture.codec in ("flac", "alac", "wav")
    assert (found.bit_depth is not None) == lossless
    assert found.has_embedded_cover == ("cover" in fixture.features)


def test_untagged_file_takes_its_name_as_title(library: Path) -> None:
    found = read_tags(library / "Loose/untagged.mp3")
    assert found.title == "untagged"
    text = {k: v for k, v in asdict(found).items() if isinstance(v, str)}
    assert {k for k, v in text.items() if v} == {"title", "codec", "container"}
    assert found.track_no is found.year is found.effective_original_year is None


# --- Formats without a fixture -----------------------------------------------


@pytest.mark.parametrize(
    ("name", "arguments", "codec", "container", "depth"),
    [
        ("a.aiff", (), "aiff", "aiff", 16),
        ("a.wv", ("-c:a", "wavpack"), "wavpack", "wv", 16),
        ("a.tta", ("-c:a", "tta"), "trueaudio", "tta", None),
        ("a.wma", ("-c:a", "wmav2"), "asf", "asf", None),
        ("a.ac3", ("-c:a", "ac3"), "ac3", "ac3", None),
        ("a.eac3", ("-c:a", "eac3"), "eac3", "ac3", None),
        ("a.mp2", ("-c:a", "mp2"), "mp2", "mp3", None),
        ("a.aac", ("-c:a", "aac"), "aac", "aac", None),
        ("a.oga", ("-c:a", "flac", "-f", "ogg"), "flac", "ogg", 16),
    ],
)
def test_reads_other_formats(
    tmp_path: Path,
    name: str,
    arguments: tuple[str, ...],
    codec: str,
    container: str,
    depth: int | None,
) -> None:
    found = read_tags(make_audio(tmp_path / name, *arguments))
    assert (found.title, found.codec, found.container) == ("a", codec, container)
    assert found.sample_rate == 44100
    assert found.length_ms == pytest.approx(500, abs=150)
    assert found.bit_depth == depth
    assert Path(name).suffix in AUDIO_EXTENSIONS


def test_audio_extensions() -> None:
    wanted = {
        ".mp3", ".m4a", ".m4b", ".aac", ".flac", ".ogg", ".oga", ".opus",
        ".wav", ".aif", ".aiff", ".wma", ".ape", ".mpc", ".wv", ".tta",
    }  # fmt: skip
    assert wanted <= AUDIO_EXTENSIONS
    assert all(e.startswith(".") and e == e.lower() for e in AUDIO_EXTENSIONS)
    assert not {".jpg", ".lrc", ".mood", ".txt"} & AUDIO_EXTENSIONS


@pytest.mark.parametrize(
    ("sample_entry", "codec"),
    [
        ("mp4a.40.2", "aac"),
        ("mp4a.40.5", "aac"),
        ("mp4a.67", "aac"),
        ("mp4a", "aac"),
        ("mp4a.40.34", "mp3"),
        ("mp4a.6B", "mp3"),
        ("alac", "alac"),
        ("ac-3", "ac3"),
        ("ec-3", "eac3"),
        ("Opus", "opus"),
        ("fLaC", "flac"),
        ("", "mp4"),
    ],
)
def test_mp4_codec_comes_from_the_stream(sample_entry: str, codec: str) -> None:
    assert tags._mp4_codec(sample_entry) == codec


def test_extension_does_not_decide_the_codec(library: Path, tmp_path: Path) -> None:
    path = tmp_path / "really-flac.mp3"
    shutil.copyfile(library / "Alex Band/First Light/02 Noon.flac", path)
    assert read_tags(path).codec == "flac"


# --- Tags of every family ----------------------------------------------------


def id3_frames() -> list[object]:
    def text(frame: type, *values: str) -> object:
        return frame(encoding=3, text=list(values))

    return [
        text(TIT2, "Song"), text(TSOT, "Song sort"),
        text(TPE1, "Alex", "Sam"), text(TSOP, "Alex sort"),
        text(TSOA, "Album sort"), text(TSO2, "AA sort"),
        text(TCOM, "Jordan"), text(TSOC, "Jordan sort"),
        text(TCON, "Rock", "Pop"),
        COMM(encoding=3, lang="eng", desc="iTunNORM", text=["0000"]),
        COMM(encoding=3, lang="eng", desc="", text=["A note"]),
        text(TRCK, "3/12"), text(TPOS, "1/2"), text(TDRC, "1997-05-21"),
        text(TDOR, "1969"), text(TCMP, "1"),
    ]  # fmt: skip


def check_all_fields(path: Path) -> None:
    found = read_tags(path)
    assert (found.title, found.title_sort) == ("Song", "Song sort")
    assert (found.artist, found.artist_sort) == ("Alex, Sam", "Alex sort")
    assert (found.album_sort, found.album_artist_sort) == ("Album sort", "AA sort")
    assert (found.composer, found.composer_sort) == ("Jordan", "Jordan sort")
    assert (found.genre, found.genres) == ("Rock", "Rock; Pop")
    assert found.comment == "A note"
    assert (found.track_no, found.disc_no) == (3, 1)
    assert (found.year, found.original_year, found.effective_original_year) == (1997, 1969, 1969)
    assert found.compilation_tag


def test_id3_fields(library: Path, tmp_path: Path) -> None:
    check_all_fields(mp3_with(library, tmp_path, *id3_frames()))


VORBIS = {
    "title": "Song", "titlesort": "Song sort", "artist": ["Alex", "Sam"],
    "artistsort": "Alex sort", "albumsort": "Album sort", "albumartistsort": "AA sort",
    "composer": "Jordan", "composersort": "Jordan sort", "genre": ["Rock", "Pop"],
    "comment": "A note", "tracknumber": "3/12", "discnumber": "1", "date": "1997-05-21",
    "originaldate": "1969-01-01", "compilation": "1",
}  # fmt: skip


def test_vorbis_fields(library: Path, tmp_path: Path) -> None:
    check_all_fields(flac_with(tmp_path, **VORBIS))


@pytest.mark.parametrize(("codec", "kind"), [("vorbis", OggVorbis), ("opus", OggOpus)])
def test_ogg_fields(library: Path, tmp_path: Path, codec: str, kind: type) -> None:
    path = fixture_copy(library, tmp_path, codec)
    audio = kind(path)
    for key, value in VORBIS.items():
        audio[key] = value
    audio.save()
    check_all_fields(path)


def test_mp4_fields(library: Path, tmp_path: Path) -> None:
    path = fixture_copy(library, tmp_path, "aac")
    audio = MP4(path)
    audio.tags.update(
        {
            "\xa9nam": ["Song"], "sonm": ["Song sort"], "\xa9ART": ["Alex", "Sam"],
            "soar": ["Alex sort"], "soal": ["Album sort"], "soaa": ["AA sort"],
            "\xa9wrt": ["Jordan"], "soco": ["Jordan sort"], "\xa9gen": ["Rock", "Pop"],
            "\xa9cmt": ["A note"], "trkn": [(3, 12)], "disk": [(1, 2)],
            "\xa9day": ["1997-05-21"], "cpil": True,
            "----:com.apple.iTunes:originalyear": [MP4FreeForm(b"1969")],
        }
    )  # fmt: skip
    audio.save()
    check_all_fields(path)


APE = VORBIS | {"Album Artist": "Alex", "Track": "3/12", "Year": "1997"}
for key in ("tracknumber", "date"):
    del APE[key]


@pytest.mark.parametrize(
    ("name", "arguments", "kind"),
    [("a.wv", ("-c:a", "wavpack"), WavPack), ("a.tta", ("-c:a", "tta"), None)],
)
def test_apev2_fields(
    tmp_path: Path, name: str, arguments: tuple[str, ...], kind: type | None
) -> None:
    path = make_audio(tmp_path / name, *arguments)
    ape = APEv2()
    for key, value in APE.items():
        ape[key] = value
    ape.save(path)
    assert isinstance(mutagen.File(path), kind or TrueAudio)
    check_all_fields(path)
    assert read_tags(path).album_artist == "Alex"


def test_asf_fields(tmp_path: Path) -> None:
    path = make_audio(tmp_path / "a.wma", "-c:a", "wmav2")
    audio = ASF(path)
    audio.tags.clear()
    for key, value in {
        "Title": "Song", "WM/TitleSortOrder": "Song sort", "Author": ["Alex", "Sam"],
        "WM/ArtistSortOrder": "Alex sort", "WM/AlbumSortOrder": "Album sort",
        "WM/AlbumArtistSortOrder": "AA sort", "WM/Composer": "Jordan",
        "WM/ComposerSortOrder": "Jordan sort", "WM/Genre": ["Rock", "Pop"],
        "Description": "A note", "WM/TrackNumber": "3/12", "WM/PartOfSet": "1/2",
        "WM/Year": "1997", "WM/OriginalReleaseYear": "1969", "WM/IsCompilation": True,
    }.items():  # fmt: skip
        audio.tags[key] = value
    audio.save()
    check_all_fields(path)


def test_aiff_and_aac_read_id3(tmp_path: Path) -> None:
    aiff = make_audio(tmp_path / "a.aiff")
    audio = AIFF(aiff)
    audio.add_tags()
    for frame in id3_frames():
        audio.tags.add(frame)
    audio.save()
    check_all_fields(aiff)

    aac = make_audio(tmp_path / "a.aac", "-c:a", "aac")
    id3 = ID3()
    for frame in id3_frames():
        id3.add(frame)
    id3.save(aac)
    check_all_fields(aac)


@pytest.mark.parametrize("name", ["a.ape", "a.mpc"])
def test_formats_that_cannot_be_made_here_share_the_apev2_mapping(name: str) -> None:
    ape = APEv2()
    ape["Title"] = "Song"
    ape["MUSICBRAINZ_TRACKID"] = UUIDS[0]
    ape["Cover Art (Front)"] = APEValue(b"front.jpg\x00" + FRONT, 1)
    fields = tags._fields(ape)
    assert (fields["title"], fields["mb_recording"]) == (["Song"], [UUIDS[0]])
    assert Path(name).suffix in AUDIO_EXTENSIONS


def test_id3_credit_lists_are_no_obstacle(library: Path, tmp_path: Path) -> None:
    people = [["producer", "Jordan"]]
    path = mp3_with(
        library,
        tmp_path,
        TIPL(encoding=3, people=people),
        TMCL(encoding=3, people=people),
        TIT2(encoding=3, text="Song"),
    )
    assert read_tags(path).title == "Song"


def test_a_broken_asf_picture_is_skipped(tmp_path: Path) -> None:
    path = make_audio(tmp_path / "a.wma", "-c:a", "wmav2")
    audio = ASF(path)
    audio.tags["WM/Picture"] = [ASFByteArrayAttribute(b""), "words"]
    audio.save()
    assert read_embedded_cover(path) is None
    assert not read_tags(path).has_embedded_cover


def test_compilation_is_false_unless_set(library: Path, tmp_path: Path) -> None:
    assert not read_tags(flac_with(tmp_path, compilation="0")).compilation_tag


# --- Several values and odd values -------------------------------------------


@pytest.mark.parametrize(
    ("value", "number"),
    [
        ("3", 3), ("3/12", 3), (" 07 ", 7), ("0", None), ("A2", None), ("-1", None),
        ("", None), ("3.5", None), ("9" * 30, None), ("/12", None),
    ],
)  # fmt: skip
def test_track_numbers(library: Path, tmp_path: Path, value: str, number: int | None) -> None:
    found = read_tags(flac_with(tmp_path, tracknumber=value, discnumber=value))
    assert found.track_no == found.disc_no == number


@pytest.mark.parametrize(
    ("value", "year"),
    [
        ("1997", 1997), ("1997-05-21", 1997), ("1997/05/21", 1997), ("97", None),
        ("0000", None), ("May 1997", None), ("19970", None), ("soon", None),
    ],
)  # fmt: skip
def test_years(library: Path, tmp_path: Path, value: str, year: int | None) -> None:
    assert read_tags(flac_with(tmp_path, date=value)).year == year


def test_fallbacks(library: Path, tmp_path: Path) -> None:
    plain = read_tags(flac_with(tmp_path, artist="Alex", date="1997"))
    assert (plain.effective_album_artist, plain.effective_original_year) == ("Alex", 1997)
    own = read_tags(
        flac_with(tmp_path, artist="Alex", albumartist="Sam", date="1997", originalyear="1969")
    )
    assert (own.effective_album_artist, own.effective_original_year) == ("Sam", 1969)


@pytest.mark.parametrize(
    "frame",
    [TDOR(encoding=3, text="1969-02-01"), TXXX(encoding=3, desc="originalyear", text="1969")],
    ids=["TDOR", "TXXX"],
)
def test_original_year_in_id3(library: Path, tmp_path: Path, frame: object) -> None:
    assert read_tags(mp3_with(library, tmp_path, frame)).original_year == 1969


def test_tory_from_id3v23(library: Path, tmp_path: Path) -> None:
    path = mp3_with(library, tmp_path, TORY(encoding=3, text="1969"), version=3)
    assert read_tags(path).original_year == 1969


@pytest.mark.parametrize("key", ["originaldate", "ORIGINALDATE", "originalyear"])
def test_original_year_in_mp4(library: Path, tmp_path: Path, key: str) -> None:
    path = fixture_copy(library, tmp_path, "aac")
    audio = MP4(path)
    audio.tags[f"----:com.apple.iTunes:{key}"] = [MP4FreeForm(b"1969")]
    audio.save()
    assert read_tags(path).original_year == 1969


def test_id3v23_slashed_and_numeric_genres(library: Path, tmp_path: Path) -> None:
    path = mp3_with(library, tmp_path, TCON(encoding=3, text=["(17)/Blues", "8"]), version=3)
    assert read_tags(path).genres == "Rock; Blues; Jazz"


def test_id3v24_keeps_a_slash_in_a_genre(library: Path, tmp_path: Path) -> None:
    path = mp3_with(library, tmp_path, TCON(encoding=3, text=["Pop/Funk", "(17)"]))
    assert read_tags(path).genres == "Pop/Funk; Rock"


def test_a_slash_in_an_artist_stays(library: Path, tmp_path: Path) -> None:
    path = mp3_with(library, tmp_path, TPE1(encoding=3, text="AC/DC"), version=3)
    assert read_tags(path).artist == "AC/DC"


def test_nul_and_blanks_are_stripped(library: Path, tmp_path: Path) -> None:
    found = read_tags(flac_with(tmp_path, title="  So\x00ng \x00", genre=["  ", "Rock"]))
    assert (found.title, found.genre, found.genres) == ("Song", "Rock", "Rock")


def test_broken_utf8_in_a_comment_never_raises(library: Path, tmp_path: Path) -> None:
    path = flac_with(tmp_path, title="XXXX")
    path.write_bytes(path.read_bytes().replace(b"XXXX", b"a\xff\xfeb"))
    title = read_tags(path).title
    assert title.startswith("a") and title.endswith("b")
    title.encode("utf-8")


def test_broken_apev2_text_costs_only_the_tags(tmp_path: Path) -> None:
    path = make_audio(tmp_path / "Night.wv", "-c:a", "wavpack")
    ape = APEv2()
    ape["Title"] = "XXXX"
    ape.save(path)
    path.write_bytes(path.read_bytes().replace(b"XXXX", b"a\xff\xfeb"))
    found = read_tags(path)
    assert (found.title, found.codec, found.sample_rate) == ("Night", "wavpack", 44100)


def test_a_surrogate_never_reaches_the_database() -> None:
    assert tags._clean("a\udcffb").encode("utf-8") == b"a?b"


def test_a_file_name_that_is_not_utf8(library: Path, tmp_path: Path) -> None:
    path = tmp_path / os.fsdecode(b"caf\xe9.mp3")
    shutil.copyfile(library / "Loose/untagged.mp3", path)
    assert read_tags(path).title == "caf?"


# --- MusicBrainz -------------------------------------------------------------


def check_ids(path: Path) -> None:
    found = read_tags(path)
    assert [getattr(found, name) for name in MB_FIELDS] == UUIDS


def test_musicbrainz_from_id3(library: Path, tmp_path: Path) -> None:
    frames: list[object] = [
        TXXX(encoding=3, desc=f"MusicBrainz {name}", text=[uuid.upper(), UUIDS[0]])
        for name, uuid in zip(MB_NAMES[:4], UUIDS[:4], strict=True)
    ]
    frames.append(UFID(owner="http://musicbrainz.org", data=UUIDS[4].encode()))
    frames.append(TXXX(encoding=3, desc="MusicBrainz Release Track Id", text=UUIDS[0]))
    check_ids(mp3_with(library, tmp_path, *frames))


def test_musicbrainz_from_vorbis(library: Path, tmp_path: Path) -> None:
    comments: dict[str, str | list[str]] = {
        f"musicbrainz_{name}": uuid for name, uuid in zip(MB_VORBIS, UUIDS, strict=True)
    }
    comments["musicbrainz_releasetrackid"] = UUIDS[0]
    check_ids(flac_with(tmp_path, **comments))


def test_musicbrainz_from_mp4(library: Path, tmp_path: Path) -> None:
    path = fixture_copy(library, tmp_path, "aac")
    audio = MP4(path)
    for name, uuid in zip(MB_NAMES, UUIDS, strict=True):
        audio.tags[f"----:com.apple.iTunes:MusicBrainz {name}"] = [MP4FreeForm(uuid.encode())]
    audio.save()
    check_ids(path)


def test_musicbrainz_from_asf() -> None:
    asf = ASFTags()
    for name, uuid in zip(MB_NAMES, UUIDS, strict=True):
        asf[f"MusicBrainz/{name}"] = uuid
    fields = tags._fields(asf)
    keys = ("mb_artist", "mb_albumartist", "mb_release", "mb_releasegroup", "mb_recording")
    assert [fields[key][0] for key in keys] == UUIDS


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (f"{UUIDS[0]}/{UUIDS[1]}", UUIDS[0]),
        (f"{UUIDS[0]}; {UUIDS[1]}", UUIDS[0]),
        ("not-an-id", ""),
        (UUIDS[0][:-1], ""),
        (UUIDS[0] + "0", ""),
    ],
)
def test_only_well_formed_ids(library: Path, tmp_path: Path, value: str, expected: str) -> None:
    path = flac_with(tmp_path, musicbrainz_albumid=value)
    assert read_tags(path).mb_release_id == expected


def test_utf16_freeform_atom() -> None:
    value = MP4FreeForm("Song".encode("utf-16-be"), dataformat=AtomDataType.UTF16)
    atoms = MP4Tags()
    atoms["----:com.apple.iTunes:LYRICS"] = [value]
    assert tags._fields(atoms)["lyrics"] == ["Song"]


# --- Lyrics ------------------------------------------------------------------


def test_fixture_lyrics(library: Path) -> None:
    assert read_embedded_lyrics(library / "Alex Band/First Light/01 Morning.mp3") == [LYRICS]
    assert read_embedded_lyrics(library / "Loose/untagged.mp3") == []


def test_synchronized_frame_becomes_lrc_and_comes_first(library: Path, tmp_path: Path) -> None:
    path = mp3_with(
        library,
        tmp_path,
        USLT(encoding=3, lang="eng", desc="", text="Plain words"),
        SYLT(encoding=3, lang="eng", format=2, type=1, desc="",
             text=[("First line", 0), ("Second line", 61_500)]),
    )  # fmt: skip
    assert read_embedded_lyrics(path) == [
        "[00:00.00]First line\n[01:01.50]Second line",
        "Plain words",
    ]


def test_synchronized_syllables_are_joined(library: Path, tmp_path: Path) -> None:
    entries = [("Mor", 0), ("ning ", 200), ("comes", 400), ("\nAgain", 1000)]
    path = mp3_with(
        library,
        tmp_path,
        SYLT(encoding=3, lang="eng", format=2, type=1, desc="", text=entries),
    )
    assert read_embedded_lyrics(path) == ["[00:00.00]Morning comes\n[00:01.00]Again"]


def test_synchronized_frame_counted_in_frames_is_plain(library: Path, tmp_path: Path) -> None:
    path = mp3_with(
        library,
        tmp_path,
        SYLT(encoding=3, lang="eng", format=1, type=1, desc="", text=[("One", 1), ("Two", 2)]),
    )
    assert read_embedded_lyrics(path) == ["One\nTwo"]


def test_vorbis_lyrics_put_lrc_first(library: Path, tmp_path: Path) -> None:
    path = flac_with(tmp_path, unsyncedlyrics="Unsynced", lyrics=LRC, syncedlyrics="x")
    assert read_embedded_lyrics(path) == [LRC.strip(), "x", "Unsynced"]
    path = flac_with(tmp_path, lyrics="Plain", syncedlyrics=LRC, unsyncedlyrics="Plain")
    assert read_embedded_lyrics(path) == [LRC.strip(), "Plain"]


def test_mp4_lyrics(library: Path, tmp_path: Path) -> None:
    path = fixture_copy(library, tmp_path, "aac")
    audio = MP4(path)
    audio.tags["\xa9lyr"] = [LYRICS]
    audio.save()
    assert read_embedded_lyrics(path) == [LYRICS]


# --- Covers ------------------------------------------------------------------


def picture(kind: int, data: bytes) -> Picture:
    result = Picture()
    result.type, result.mime, result.data = kind, "image/jpeg", data
    return result


def block(kind: int, data: bytes) -> str:
    return base64.b64encode(picture(kind, data).write()).decode("ascii")


def check_cover(path: Path, expected: bytes) -> None:
    assert read_embedded_cover(path) == expected
    assert read_tags(path).has_embedded_cover


def test_fixture_cover(library: Path) -> None:
    cover = read_embedded_cover(library / "Alex Band/First Light/01 Morning.mp3")
    assert cover is not None and cover.startswith(b"\xff\xd8")
    assert read_embedded_cover(library / "Loose/untagged.mp3") is None


@pytest.mark.parametrize(("kinds", "expected"), [((4, 3), FRONT), ((4, 6), BACK)])
def test_front_cover_or_else_the_first(
    library: Path, tmp_path: Path, kinds: tuple[int, int], expected: bytes
) -> None:
    pictures = list(zip(kinds, (BACK, FRONT), strict=True))
    mp3 = mp3_with(
        library,
        tmp_path,
        *(APIC(encoding=3, mime="image/jpeg", type=k, desc=str(k), data=d) for k, d in pictures),
    )
    check_cover(mp3, expected)

    flac = flac_with(tmp_path)
    audio = FLAC(flac)
    for kind, data in pictures:
        audio.add_picture(picture(kind, data))
    audio.save()
    check_cover(flac, expected)

    ogg = fixture_copy(library, tmp_path, "vorbis")
    comments = OggVorbis(ogg)
    comments["metadata_block_picture"] = ["!broken!", *(block(k, d) for k, d in pictures)]
    comments.save()
    check_cover(ogg, expected)


def test_old_ogg_coverart(library: Path, tmp_path: Path) -> None:
    path = fixture_copy(library, tmp_path, "opus")
    audio = OggOpus(path)
    audio["coverart"] = base64.b64encode(FRONT).decode("ascii")
    audio.save()
    check_cover(path, FRONT)


def test_mp4_cover(library: Path, tmp_path: Path) -> None:
    path = fixture_copy(library, tmp_path, "alac")
    audio = MP4(path)
    audio.tags["covr"] = [MP4Cover(FRONT), MP4Cover(BACK)]
    audio.save()
    check_cover(path, FRONT)


def test_apev2_cover(tmp_path: Path) -> None:
    path = make_audio(tmp_path / "a.wv", "-c:a", "wavpack")
    ape = APEv2()
    ape["Cover Art (Back)"] = APEValue(b"back.jpg\x00" + BACK, 1)
    ape["Cover Art (Front)"] = APEValue(b"front.jpg\x00" + FRONT, 1)
    ape.save(path)
    check_cover(path, FRONT)


def test_asf_cover(tmp_path: Path) -> None:
    def value(kind: int, data: bytes) -> ASFByteArrayAttribute:
        text = "image/jpeg\x00desc\x00".encode("utf-16-le")
        return ASFByteArrayAttribute(bytes([kind]) + len(data).to_bytes(4, "little") + text + data)

    path = make_audio(tmp_path / "a.wma", "-c:a", "wmav2")
    audio = ASF(path)
    audio.tags["WM/Picture"] = [value(4, BACK), value(3, FRONT)]
    audio.save()
    check_cover(path, FRONT)


# --- Unreadable files --------------------------------------------------------

READERS = [read_tags, read_embedded_cover, read_embedded_lyrics]


def assert_unreadable(read: Callable[[Path], object], path: Path) -> str:
    with pytest.raises(UnreadableFile) as caught:
        read(path)
    reason = str(caught.value)
    assert 0 < len(reason) < 60
    assert str(path.parent) not in reason
    return reason


@pytest.mark.parametrize("read", READERS)
def test_files_that_are_not_audio(tmp_path: Path, read: Callable[[Path], object]) -> None:
    for name in ("a.mp3", "a.flac", "a.ogg", "a.m4a", "a.wav", "a.wv", "a.wma", "a.aac"):
        (tmp_path / name).write_text("These are only words.\n" * 40)
        assert_unreadable(read, tmp_path / name)
    (tmp_path / "empty.mp3").touch()
    assert assert_unreadable(read, tmp_path / "empty.mp3") == "empty file"
    assert assert_unreadable(read, tmp_path / "none.mp3") == "file not found"
    (tmp_path / "folder.mp3").mkdir()
    assert assert_unreadable(read, tmp_path / "folder.mp3") == "not a regular file"
    os.mkfifo(tmp_path / "pipe.mp3")  # opening it would block for ever
    assert assert_unreadable(read, tmp_path / "pipe.mp3") == "not a regular file"


@pytest.mark.skipif(os.geteuid() == 0, reason="root reads any file")
def test_a_file_without_permission(library: Path, tmp_path: Path) -> None:
    path = tmp_path / "locked.mp3"
    shutil.copyfile(library / "Loose/untagged.mp3", path)
    path.chmod(0)
    assert assert_unreadable(read_tags, path) == "permission denied"


@pytest.mark.parametrize("fixture", FIXTURES[:7], ids=lambda f: f.codec)
def test_truncated_files(library: Path, tmp_path: Path, fixture: Fixture) -> None:
    """Cut in the first bytes it is unreadable. Cut anywhere, mutagen's errors stay inside."""
    data = (library / fixture.path).read_bytes()
    path = tmp_path / f"cut{Path(fixture.path).suffix}"
    path.write_bytes(data[:30])
    assert_unreadable(read_tags, path)
    for length in [*range(1, 200, 7), *range(200, len(data), max(len(data) // 40, 1))]:
        path.write_bytes(data[:length])
        for read in READERS:
            with contextlib.suppress(UnreadableFile):
                read(path)


def test_reading_changes_nothing(library_copy: Path) -> None:
    paths = [library_copy / f.path for f in FIXTURES]
    before = [(p.stat().st_size, p.stat().st_mtime_ns, p.read_bytes()) for p in paths]
    for path in paths:
        path.chmod(0o444)
        for read in READERS:
            read(path)
    assert [(p.stat().st_size, p.stat().st_mtime_ns, p.read_bytes()) for p in paths] == before


@pytest.mark.parametrize("suffix", [".mp3", ".m4a", ".flac", ".aac", ".wv", ".dsf"])
def test_binary_noise_is_not_audio(tmp_path: Path, suffix: str) -> None:
    noise = tmp_path / f"noise{suffix}"
    noise.write_bytes(b"\xff\xd8\xff\xe0" + random.Random(1).randbytes(60_000))
    assert_unreadable(read_tags, noise)


def test_an_mp3_tagged_only_with_apev2(library: Path, tmp_path: Path) -> None:
    path = fixture_copy(library, tmp_path, "mp3")
    ape = APEv2()
    ape["Title"] = "Song"
    ape.save(path)
    assert (read_tags(path).title, read_tags(path).codec) == ("Song", "mp3")


def test_broken_asf_text_is_reported_not_raised_through(tmp_path: Path) -> None:
    """mutagen refuses the whole WMA for a lone surrogate in one tag."""
    path = make_audio(tmp_path / "a.wma", "-c:a", "wmav2")
    audio = ASF(path)
    audio.tags["Title"] = "XXXX"
    audio.save()
    broken = b"a\0\x00\xd8b\0c\0"
    path.write_bytes(path.read_bytes().replace("XXXX".encode("utf-16-le"), broken))
    assert_unreadable(read_tags, path)
