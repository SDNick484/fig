import errno
import os
import shutil
from pathlib import Path

import pytest

from fig.stream.files import FileMissing, LibraryUnavailable, open_in_library
from tests.stream.conftest import open_files


@pytest.fixture
def root(tmp_path: Path) -> Path:
    root = tmp_path / "music"
    (root / "album").mkdir(parents=True)
    (root / "album" / "song.mp3").write_bytes(b"song")
    (tmp_path / "private").mkdir()
    (tmp_path / "private" / "song.mp3").write_bytes(b"secret")
    return root


def read(root: Path, path: str) -> bytes:
    with open_in_library(root, path) as file:
        return file.read(100, 0)


def test_an_open_file_no_longer_depends_on_its_name(root: Path) -> None:
    path = root / "album" / "song.mp3"
    with open_in_library(root, "album/song.mp3") as file:
        path.unlink()
        path.write_bytes(b"another")
        assert (file.size, file.read(100, 0), file.read(2, 1)) == (4, b"song", b"on")


def test_links_that_stay_inside(root: Path, tmp_path: Path) -> None:
    (root / "file.mp3").symlink_to("album/song.mp3")
    (root / "folder").symlink_to(root / "album")
    (tmp_path / "mount").symlink_to(root)
    assert read(root, "file.mp3") == b"song"
    assert read(root, "folder/song.mp3") == b"song"
    assert read(tmp_path / "mount", "album/song.mp3") == b"song"


@pytest.mark.parametrize(
    "path",
    [
        "file.mp3", "folder/song.mp3", "../private/song.mp3", "/etc/hostname", "beside.mp3",
        "", ".", "album", "pipe.mp3", "loop.mp3", "dangling.mp3", "nowhere/song.mp3",
        "album/song.mp3/more", "null\0.mp3", "x" * 300,
    ],
)  # fmt: skip
def test_nothing_else_opens(root: Path, tmp_path: Path, path: str) -> None:
    (root / "file.mp3").symlink_to(tmp_path / "private" / "song.mp3")
    (root / "folder").symlink_to("../private")
    (tmp_path / "music-2").mkdir()  # starts with the same letters
    (tmp_path / "music-2" / "song.mp3").write_bytes(b"secret")
    (root / "beside.mp3").symlink_to(tmp_path / "music-2" / "song.mp3")
    os.mkfifo(root / "pipe.mp3")
    (root / "loop.mp3").symlink_to("loop.mp3")
    (root / "dangling.mp3").symlink_to("gone.mp3")
    with pytest.raises(FileMissing):
        open_in_library(root, path)
    assert open_files(tmp_path) == []


@pytest.mark.parametrize("swapped", ["album", "album/song.mp3"])
def test_a_link_put_there_after_the_check(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, swapped: str
) -> None:
    real = os.path.realpath

    def resolve_then_swap(path: Path, *, strict: bool) -> str:
        found = real(path, strict=strict)
        if found.endswith("song.mp3"):
            target = tmp_path / "private" / Path(swapped).relative_to("album")
            if swapped == "album":
                shutil.rmtree(root / "album")
            else:
                (root / swapped).unlink()
            (root / swapped).symlink_to(target)
        return found

    monkeypatch.setattr(os.path, "realpath", resolve_then_swap)
    with pytest.raises(FileMissing):
        open_in_library(root, "album/song.mp3")


def test_a_library_that_is_gone_or_fails(root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(LibraryUnavailable):
        open_in_library(root / "nowhere", "album/song.mp3")

    def fail(*args: object, **kwargs: object) -> int:
        raise OSError(errno.ESTALE, "Stale file handle")

    monkeypatch.setattr(os, "open", fail)
    with pytest.raises(LibraryUnavailable):
        open_in_library(root, "album/song.mp3")
