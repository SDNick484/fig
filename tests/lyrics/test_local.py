import os
from pathlib import Path

import pytest
from mutagen.id3 import ID3, SYLT, USLT

from fig.lyrics import local
from fig.lyrics.local import LocalLyrics, find_local

SYNCED = "[00:00.00]First line\n[00:00.50]Second line\n"
SONG = "Band/Album/01 Song.mp3"


@pytest.fixture
def root(tmp_path: Path) -> Path:
    """A library with one song. Only its tags are read, so no audio is needed."""
    folder = tmp_path / "music" / "Band" / "Album"
    folder.mkdir(parents=True)
    return tmp_path / "music"


def song(root: Path, *frames: object) -> None:
    """A tiny MP3 of silent frames with the given ID3 frames."""
    path = root / SONG
    path.write_bytes((b"\xff\xfb\x90\x00" + bytes(413)) * 4)
    tags = ID3()
    for frame in frames:
        tags.add(frame)
    tags.save(path)


def uslt(text: str) -> USLT:
    return USLT(encoding=3, lang="eng", desc="", text=text)


def beside(root: Path, name: str, content: str | bytes) -> Path:
    path = root / "Band/Album" / name
    path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return path


def found(root: Path) -> tuple[str, str, bool] | None:
    lyrics = find_local(root, SONG)
    return None if lyrics is None else (lyrics.source, lyrics.plain, lyrics.lines is not None)


def test_the_order(root: Path) -> None:
    song(root, uslt("[00:01.00]tag synced"))
    lrc = beside(root, "01 Song.lrc", "[00:01.00]file synced")
    txt = beside(root, "01 Song.txt", "text file")
    assert found(root) == ("tag", "tag synced", True)
    song(root, uslt("tag plain"))
    assert found(root) == ("lrc file", "file synced", True)
    lrc.write_text("[ar:Alex]\nfile plain")
    assert found(root) == ("tag", "tag plain", False)
    song(root)
    assert found(root) == ("lrc file", "file plain", False)
    lrc.unlink()
    assert found(root) == ("text file", "text file", False)
    txt.unlink()
    assert found(root) is None


def test_synced_lines_and_plain(root: Path) -> None:
    song(root)
    beside(root, "01 Song.lrc", SYNCED)
    lyrics = find_local(root, SONG)
    assert isinstance(lyrics, LocalLyrics)
    assert lyrics.plain == "First line\nSecond line"
    assert lyrics.lines is not None
    assert [(line.ms, line.text) for line in lyrics.lines] == [
        (0, "First line"),
        (500, "Second line"),
    ]


def test_timed_id3_frame(root: Path) -> None:
    song(root, SYLT(encoding=3, lang="eng", format=2, type=1, desc="", text=[("Hello", 1500)]))
    lyrics = find_local(root, SONG)
    assert lyrics is not None and lyrics.lines is not None
    assert (lyrics.source, lyrics.lines[0].ms, lyrics.plain) == ("tag", 1500, "Hello")


def test_brackets_in_plain_lyrics_stay(root: Path) -> None:
    song(root, uslt("[Chorus]\r\nla la\r\n\r\n[Verse]"))
    assert found(root) == ("tag", "[Chorus]\nla la\n\n[Verse]", False)


@pytest.mark.parametrize("name", ["01 Song.lrc", "01 Song.txt"])
def test_only_metadata_is_no_lyrics(root: Path, name: str) -> None:
    song(root, uslt("[ar:Alex Band]\n[ti:Song]"))
    beside(root, name, "[ar:Alex Band]\n[by:Sam]\n")
    assert found(root) is None


def test_timestamps_without_words_are_no_lyrics(root: Path) -> None:
    song(root)
    beside(root, "01 Song.lrc", "[00:00.00]\n[00:01.00]\n")
    beside(root, "01 Song.txt", "words")
    assert found(root) == ("text file", "words", False)


def test_a_broken_lrc_still_shows_its_words(root: Path) -> None:
    song(root)
    beside(root, "01 Song.lrc", "[ti:Song]\n[00:01.00]<00:01.00>one\ntwo")
    assert found(root) == ("lrc file", "one\ntwo", False)


@pytest.mark.parametrize("name", ["01 SONG.LRC", "01 song.Lrc", "01 Song.TXT"])
def test_names_match_in_any_case(root: Path, name: str) -> None:
    song(root)
    beside(root, name, "words")
    assert found(root) is not None


@pytest.mark.parametrize("name", ["01 Song (live).txt", "01.txt", "01 Song.mp3.txt", "notes.txt"])
def test_other_names_are_not_used(root: Path, name: str) -> None:
    song(root)
    beside(root, name, "words")
    assert found(root) is None


def test_the_folder_is_listed_once(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    song(root)
    beside(root, "01 Song.txt", "words")
    listed: list[Path] = []
    scandir = os.scandir

    def counted(path: Path) -> object:
        listed.append(path)
        return scandir(path)

    monkeypatch.setattr(local.os, "scandir", counted)
    assert found(root) is not None
    assert len(listed) == 1


@pytest.mark.parametrize(
    "content",
    [
        "café".encode(),
        "café".encode("utf-8-sig"),
        "café".encode("utf-16"),
        b"\xfe\xff" + "café".encode("utf-16-be"),
        "café".encode("latin-1"),
        "ca\x00fé\x00".encode(),
    ],
    ids=["utf-8", "utf-8-bom", "utf-16", "utf-16-be", "latin-1", "nul"],
)
def test_text_encodings(root: Path, content: bytes) -> None:
    song(root)
    beside(root, "01 Song.txt", content)
    assert found(root) == ("text file", "café", False)


def test_files_over_the_limit_are_ignored(root: Path) -> None:
    song(root)
    beside(root, "01 Song.lrc", "[00:01.00]a\n" + "\n" * (1024 * 1024))
    beside(root, "01 Song.txt", "a" * (1024 * 1024))
    assert found(root) == ("text file", "a" * (1024 * 1024), False)


def test_a_link_out_of_the_library_is_not_followed(root: Path, tmp_path: Path) -> None:
    song(root)
    outside = tmp_path / "secret.txt"
    outside.write_text("secret")
    (root / "Band/Album/01 Song.txt").symlink_to(outside)
    assert found(root) is None


def test_a_link_inside_the_library_is_followed(root: Path) -> None:
    song(root)
    (root / "words.txt").write_text("words")
    (root / "Band/Album/01 Song.txt").symlink_to(root / "words.txt")
    assert found(root) == ("text file", "words", False)


def test_a_folder_or_song_outside_the_library(root: Path, tmp_path: Path) -> None:
    song(root, uslt("tag"))
    (tmp_path / "outside.txt").write_text("secret")
    (tmp_path / "outside.mp3").write_bytes((root / SONG).read_bytes())
    assert find_local(root, "../outside.mp3") is None
    (root / "away").symlink_to(tmp_path)
    assert find_local(root, "away/outside.mp3") is None


def test_missing_and_unreadable_files_are_not_errors(root: Path) -> None:
    assert find_local(root, "gone/away.mp3") is None
    assert find_local(root, SONG) is None
    (root / "Band/Album/01 Song.txt").mkdir()  # not a file
    os.mkfifo(root / "Band/Album/01 Song.lrc")  # opening it must not wait for a writer
    (root / SONG).write_bytes(b"not audio")
    assert find_local(root, SONG) is None
    (root / "Band/Album/loop.txt").symlink_to("loop.txt")
    assert find_local(root, "Band/Album/loop.mp3") is None


def test_a_missing_song_keeps_its_sidecar(root: Path) -> None:
    beside(root, "01 Song.txt", "words")
    assert found(root) == ("text file", "words", False)
