"""Scans. The share is a folder, and its failures are made by hand."""

import errno
import os
import shutil
import sqlite3
import time
from collections.abc import Callable, Iterator
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.db import Database
from fig.jobs.queue import Job, JobQueue
from fig.jobs.registry import HANDLERS
from fig.jobs.worker import JobContext, JobStopped, Worker
from fig.library import scanner, scans
from fig.library.scanner import scan
from fig.library.scans import ScanError, ScanTimer, library_status, request_scan
from scripts.make_fixtures import FIXTURES
from tests.factories import make_track
from tests.library.songs import Reads, counts, ids, missing, tracks, write_song

NOTHING = (0, 0, 0, 0)


def wait_for(condition: Callable[[], object], what: str) -> None:
    end = time.monotonic() + 60
    while not condition():
        assert time.monotonic() < end, f"gave up waiting for {what}"
        time.sleep(0.005)


class Share:
    """Makes chosen folders fail to list, as a network share does."""

    def __init__(self, root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        self.root = root
        self.failing: dict[str, int] = {}
        self.half_way: set[str] = set()
        self.before_listing: Callable[[str], None] = lambda folder: None
        real = os.scandir

        def scandir(path: Path) -> object:
            folder = os.path.relpath(path, root)
            self.before_listing(folder)
            number = self.failing.get(folder)
            if number is None:
                return real(path)
            if folder in self.half_way:
                return HalfListing(real(path), number)
            raise OSError(number, os.strerror(number))

        monkeypatch.setattr(os, "scandir", scandir)

    def unmount(self) -> None:
        """Leave the empty folder that the share was mounted on."""
        self.root.rename(self.root.with_name("elsewhere"))
        self.root.mkdir()

    def mount(self) -> None:
        self.root.rmdir()
        self.root.with_name("elsewhere").rename(self.root)


class HalfListing:
    """Gives one entry, and fails."""

    def __init__(self, listing: Iterator[os.DirEntry[str]], number: int) -> None:
        self.listing = listing
        self.number = number

    def __enter__(self) -> "HalfListing":
        return self

    def __exit__(self, *error: object) -> None:
        self.listing.close()  # type: ignore[attr-defined]

    def __iter__(self) -> Iterator[os.DirEntry[str]]:
        yield next(self.listing)
        raise OSError(self.number, os.strerror(self.number))


@pytest.fixture
def share(music: Path, monkeypatch: pytest.MonkeyPatch) -> Share:
    return Share(music, monkeypatch)


@pytest.fixture
def filled(
    ctx: JobContext, music: Path, reads: Reads, db: Database
) -> dict[str, dict[str, object]]:
    """Two songs in each of three folders and one in the root, scanned. The tracks as they are."""
    for folder in "abc":
        for number in (1, 2):
            write_song(music / f"{folder}/{number}.mp3", album=folder, track_no=number)
    write_song(music / "root.mp3")
    assert counts(scan(ctx)) == (7, 0, 0, 0)
    reads.take()
    return tracks(db)


# --- What a scan does --------------------------------------------------------


def test_real_files(ctx: JobContext, settings: Settings, db: Database, library: Path) -> None:
    before = {path: path.stat().st_mtime_ns for path in library.rglob("*")}
    ctx = JobContext(db, replace(settings, music_dir=library))
    result = scan(ctx)
    assert result.outcome == "finished"
    assert counts(result) == (len(FIXTURES), 0, 0, 0)
    assert result.errors == ()
    rows = tracks(db)
    assert set(rows) == {fixture.path for fixture in FIXTURES}
    noon = rows["Alex Band/First Light/02 Noon.flac"]
    file = library / "Alex Band/First Light/02 Noon.flac"
    assert noon["directory"] == "Alex Band/First Light"
    assert (noon["size"], noon["mtime_ns"]) == (file.stat().st_size, file.stat().st_mtime_ns)
    assert (noon["title"], noon["artist"], noon["track_no"]) == ("Noon", "Alex Band", 2)
    assert (noon["effective_original_year"], noon["codec"]) == (1997, "flac")
    assert noon["mb_recording_id"]
    compilations = {path for path, row in rows.items() if row["compilation_effective"]}
    assert compilations == {f.path for f in FIXTURES if "compilation" in f.features}
    assert counts(scan(ctx)) == NOTHING
    # Nothing was written to the library.
    assert {path: path.stat().st_mtime_ns for path in library.rglob("*")} == before


def test_the_root_is_the_empty_directory(filled: dict[str, dict[str, object]]) -> None:
    assert filled["root.mp3"]["directory"] == ""
    assert filled["a/1.mp3"]["directory"] == "a"


def test_a_file_changed_in_place_is_read_again(
    ctx: JobContext, db: Database, music: Path, reads: Reads, filled: dict[str, dict[str, object]]
) -> None:
    folder = (music / "a").stat()
    file = music / "a/1.mp3"
    size = file.stat().st_size
    write_song(file, album="a", track_no=1, artist="Alix")  # the same size
    os.utime(music / "a", ns=(folder.st_atime_ns, folder.st_mtime_ns))
    assert file.stat().st_size == size
    assert counts(scan(ctx)) == (0, 1, 0, 0)
    assert reads.take() == ["a/1.mp3"]
    row = tracks(db)["a/1.mp3"]
    assert row["artist"] == row["effective_album_artist"] == "Alix"
    assert row["id"] == filled["a/1.mp3"]["id"]
    assert row["added_at"] == filled["a/1.mp3"]["added_at"]
    assert row["content_key"] != filled["a/1.mp3"]["content_key"]


def test_either_size_or_time_is_enough(
    ctx: JobContext, music: Path, reads: Reads, filled: dict[str, dict[str, object]]
) -> None:
    file = music / "a/1.mp3"
    before = file.stat()
    write_song(file, album="a", track_no=1, padding=1)
    os.utime(file, ns=(before.st_atime_ns, before.st_mtime_ns))
    os.utime(music / "a/2.mp3", ns=(0, before.st_mtime_ns - 1))
    scan(ctx)
    assert reads.take() == ["a/1.mp3", "a/2.mp3"]


@pytest.mark.parametrize("mtime_ns", [0, -1_000_000_000, 4_102_444_800_123_456_789])
def test_strange_times_are_normal(
    ctx: JobContext, db: Database, music: Path, reads: Reads, mtime_ns: int
) -> None:
    write_song(music / "a.mp3")
    os.utime(music / "a.mp3", ns=(0, mtime_ns))
    assert counts(scan(ctx)) == (1, 0, 0, 0)
    assert tracks(db)["a.mp3"]["mtime_ns"] == (music / "a.mp3").stat().st_mtime_ns
    assert counts(scan(ctx)) == NOTHING
    assert reads.take() == ["a.mp3"]


def test_a_time_beyond_what_the_database_holds(
    ctx: JobContext, db: Database, music: Path, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_song(music / "a.mp3")

    class Entry:
        name, path = "a.mp3", str(music / "a.mp3")
        is_symlink = is_dir = staticmethod(lambda **options: False)

        def stat(self, *, follow_symlinks: bool) -> object:
            real = (music / "a.mp3").stat()
            return SimpleNamespace(
                st_mode=real.st_mode, st_size=real.st_size, st_mtime_ns=2**63 + 5
            )

    look_at = scanner._look_at
    monkeypatch.setattr(scanner, "_look_at", lambda entry, *others: look_at(Entry(), *others))  # type: ignore[arg-type]
    assert counts(scan(ctx)) == (1, 0, 0, 0)
    assert counts(scan(ctx)) == NOTHING


def test_a_missing_file_is_hidden_and_returns(
    ctx: JobContext,
    db: Database,
    music: Path,
    reads: Reads,
    tmp_path: Path,
    filled: dict[str, dict[str, object]],
) -> None:
    before = int(time.time())
    (music / "a/1.mp3").rename(tmp_path / "aside")
    assert counts(scan(ctx)) == (0, 0, 0, 1)
    assert missing(db) == {"a/1.mp3"}
    since = tracks(db)["a/1.mp3"]["missing_since"]
    assert isinstance(since, int)
    assert since >= before
    assert counts(scan(ctx)) == NOTHING  # counted once
    assert tracks(db)["a/1.mp3"]["missing_since"] == since
    (tmp_path / "aside").rename(music / "a/1.mp3")
    assert counts(scan(ctx)) == (0, 1, 0, 0)
    assert tracks(db) == filled
    assert reads.take() == []


def test_a_file_that_returns_changed_keeps_its_id(
    ctx: JobContext, db: Database, music: Path, reads: Reads, filled: dict[str, dict[str, object]]
) -> None:
    (music / "a/1.mp3").unlink()
    scan(ctx)
    write_song(music / "a/1.mp3", title="Other", padding=5)
    assert counts(scan(ctx)) == (0, 1, 0, 0)
    assert missing(db) == set()
    assert ids(db) == {path: row["id"] for path, row in filled.items()}


def test_hidden_and_other_files_are_skipped(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    for name in ("a.mp3", "B.MP3", ".hidden.mp3", ".trash/c.mp3", "cover.jpg", "mp3"):
        write_song(music / name)
    (music / "folder.mp3").mkdir()
    os.mkfifo(music / "pipe.mp3")
    assert scan(ctx).errors == ()
    assert set(tracks(db)) == {"a.mp3", "B.MP3"}


def test_links(ctx: JobContext, db: Database, music: Path, reads: Reads, tmp_path: Path) -> None:
    write_song(tmp_path / "outside/secret.mp3")
    write_song(music / "a/1.mp3")
    write_song(music / ".store/2.mp3")
    links = {
        "a/circle": music / "a",
        "a/up": music,
        "out": tmp_path / "outside",
        "out.mp3": tmp_path / "outside/secret.mp3",
        "self.mp3": music / "self.mp3",
        "nowhere.mp3": music / "nothing",
        "inside.mp3": music / ".store/2.mp3",
    }
    for name, target in links.items():
        (music / name).symlink_to(target)
    # The name of this folder starts with that of the library.
    write_song(tmp_path / "music-too/3.mp3")
    (music / "beside.mp3").symlink_to("../music-too/3.mp3")
    result = scan(ctx)
    assert result.errors == ()
    assert set(tracks(db)) == {"a/1.mp3", "inside.mp3"}


def test_the_library_may_be_a_link(
    ctx: JobContext,
    settings: Settings,
    db: Database,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    write_song(tmp_path / "real/a.mp3")
    (tmp_path / "real/b.mp3").symlink_to("a.mp3")
    (tmp_path / "link").symlink_to("real")
    monkeypatch.setattr(scanner, "read_tags", Reads(tmp_path / "link"))
    scan(JobContext(db, replace(settings, music_dir=tmp_path / "link")))
    assert set(tracks(db)) == {"a.mp3", "b.mp3"}


def test_strange_names(ctx: JobContext, db: Database, music: Path, reads: Reads) -> None:
    good = ["-rf.mp3", "-folder/--help.mp3", "new\nline.mp3", "100%_'\".mp3", "\u00c9t\u00e9.mp3"]
    for name in good:
        write_song(music / name)
    bad = os.fsdecode(b"bad\xe9")
    write_song(music / f"{bad}.mp3")
    write_song(music / bad / "inside.mp3")
    (music / f"{bad}.txt").touch()
    for _ in range(2):
        result = scan(ctx)
        assert result.outcome == "finished"
        assert [error.path for error in result.errors] == ["bad\\xe9", "bad\\xe9.mp3"]
        assert "UTF-8" in result.errors[0].message
        assert set(tracks(db)) == set(good)
    assert tracks(db)["-folder/--help.mp3"]["directory"] == "-folder"


def test_the_order_is_fixed(ctx: JobContext, music: Path, reads: Reads) -> None:
    names = ["b/1.mp3", "a/2.mp3", "a/1.mp3", "c.mp3", "a/x/0.mp3", "a.mp3"]
    for name in names:
        write_song(music / name)
    scan(ctx)
    assert reads.take() == ["a.mp3", "c.mp3", "a/1.mp3", "a/2.mp3", "a/x/0.mp3", "b/1.mp3"]


# --- Files that cannot be read -----------------------------------------------


def test_a_damaged_file_is_listed_and_not_opened_again(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    write_song(music / "a.mp3")
    (music / "bad.mp3").write_text("x")
    (music / "empty.mp3").touch()
    for expected in (["a.mp3", "bad.mp3", "empty.mp3"], []):
        result = scan(ctx)
        assert result.outcome == "finished"
        assert result.errors == (
            ScanError("bad.mp3", "damaged audio file"),
            ScanError("empty.mp3", "damaged audio file"),
        )
        assert reads.take() == expected
        assert set(tracks(db)) == {"a.mp3"}
    write_song(music / "bad.mp3")
    (music / "empty.mp3").unlink()
    result = scan(ctx)
    assert counts(result) == (1, 0, 0, 0)
    assert result.errors == ()


def test_a_track_that_becomes_damaged_keeps_its_tags(
    ctx: JobContext, db: Database, music: Path, reads: Reads, filled: dict[str, dict[str, object]]
) -> None:
    (music / "a/1.mp3").write_text("x")
    for _ in range(2):
        assert scan(ctx).errors == (ScanError("a/1.mp3", "damaged audio file"),)
    assert reads.take() == ["a/1.mp3"]
    row = tracks(db)["a/1.mp3"]
    assert row["read_error"] == "damaged audio file"
    assert (row["title"], row["album"], row["id"]) == ("1", "a", filled["a/1.mp3"]["id"])
    # It moves, and is still the same track.
    (music / "a/1.mp3").rename(music / "a/9.mp3")
    result = scan(ctx)
    assert counts(result) == (0, 0, 1, 0)
    assert tracks(db)["a/9.mp3"]["title"] == "1"
    write_song(music / "a/9.mp3", title="Whole")
    assert scan(ctx).errors == ()
    assert tracks(db)["a/9.mp3"]["read_error"] == ""


@pytest.mark.parametrize("number", [errno.EACCES, errno.EIO, errno.ESTALE])
def test_a_file_that_cannot_be_opened_is_tried_again(
    ctx: JobContext,
    db: Database,
    music: Path,
    reads: Reads,
    filled: dict[str, dict[str, object]],
    number: int,
) -> None:
    """A failing share says nothing about the file, so nothing about it is stored."""
    write_song(music / "new.mp3")
    write_song(music / "a/1.mp3", title="Changed")

    def fail(path: str) -> None:
        raise OSError(number, os.strerror(number))

    def refuse(path: str) -> None:
        try:
            fail(path)
        except OSError as error:
            raise scanner.UnreadableFile("damaged audio file") from error

    reads.before = refuse
    result = scan(ctx)
    assert (result.outcome, counts(result)) == ("finished", NOTHING)
    assert [error.path for error in result.errors] == ["a/1.mp3", "new.mp3"]
    assert tracks(db) == filled
    reads.before = lambda path: None
    assert counts(scan(ctx)) == (1, 1, 0, 0)


def test_a_read_that_fails_after_the_tags_is_not_stored(
    ctx: JobContext, db: Database, music: Path, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A parser may take a failing disk for a file without tags."""
    write_song(music / "a.mp3")

    def fail(path: Path, size: int) -> str:
        raise OSError(errno.EIO, "Input/output error")

    with monkeypatch.context() as patch:
        patch.setattr(scanner, "content_key", fail)
        assert scan(ctx).errors == (ScanError("a.mp3", "Input/output error"),)
    assert tracks(db) == {}
    assert counts(scan(ctx)) == (1, 0, 0, 0)


def test_a_file_deleted_during_the_scan_is_left_to_the_next_one(
    ctx: JobContext, db: Database, music: Path, reads: Reads, filled: dict[str, dict[str, object]]
) -> None:
    write_song(music / "a/1.mp3", title="Changed")
    write_song(music / "new.mp3")
    reads.before = lambda path: (music / path).unlink()
    result = scan(ctx)
    assert (counts(result), result.errors) == (NOTHING, ())
    assert tracks(db) == filled
    assert counts(scan(ctx)) == (0, 0, 0, 1)


# --- A share that goes away --------------------------------------------------


def assert_away(ctx: JobContext, before: dict[str, dict[str, object]]) -> None:
    result = scan(ctx)
    assert result.outcome == "unavailable"
    assert tracks(ctx.db) == before
    assert library_status(ctx.db, ctx.jobs).state == "unavailable"


def test_the_root_is_gone(
    ctx: JobContext, music: Path, filled: dict[str, dict[str, object]]
) -> None:
    last = library_status(ctx.db, ctx.jobs).last_scan
    music.rename(music.with_name("elsewhere"))
    assert_away(ctx, filled)
    assert library_status(ctx.db, ctx.jobs).last_scan == last
    music.with_name("elsewhere").rename(music)
    result = scan(ctx)
    assert (result.outcome, counts(result)) == ("finished", NOTHING)
    assert library_status(ctx.db, ctx.jobs).state == "idle"


def test_the_root_is_gone_before_the_first_scan(ctx: JobContext, music: Path) -> None:
    music.rmdir()
    assert_away(ctx, {})


def test_the_root_is_an_empty_mount_point(
    ctx: JobContext, share: Share, music: Path, filled: dict[str, dict[str, object]]
) -> None:
    share.unmount()
    assert_away(ctx, filled)
    (music / "a").mkdir()
    (music / "a/readme.txt").touch()
    assert_away(ctx, filled)


def test_an_empty_library_without_tracks_is_fine(ctx: JobContext) -> None:
    assert scan(ctx).outcome == "finished"


@pytest.mark.parametrize("half_way", [False, True])
def test_the_root_fails_to_list(
    ctx: JobContext, share: Share, filled: dict[str, dict[str, object]], half_way: bool
) -> None:
    share.failing["."] = errno.EIO
    share.half_way = {"."} if half_way else set()
    assert_away(ctx, filled)


@pytest.mark.parametrize("half_way", [False, True])
def test_a_folder_that_fails_keeps_its_tracks(
    ctx: JobContext,
    db: Database,
    music: Path,
    share: Share,
    reads: Reads,
    filled: dict[str, dict[str, object]],
    half_way: bool,
) -> None:
    write_song(music / "a/deep/3.mp3")
    write_song(music / "ab/4.mp3")
    scan(ctx)
    share.failing["a"] = errno.EACCES
    share.half_way = {"a"} if half_way else set()
    # What cannot be seen is not known to be gone, so no new file may take its place.
    shutil.copy2(music / "a/deep/3.mp3", music / "copy.mp3")
    (music / "ab/4.mp3").unlink()
    (music / "b/1.mp3").unlink()
    result = scan(ctx)
    assert result.outcome == "finished"
    assert counts(result) == (1, 0, 0, 2)
    assert missing(db) == {"ab/4.mp3", "b/1.mp3"}
    assert result.errors == (ScanError("a", "cannot list the folder: Permission denied"),)
    share.failing.clear()
    result = scan(ctx)
    assert (counts(result), result.errors) == (NOTHING, ())


def test_a_file_that_cannot_be_looked_at_keeps_its_track(
    ctx: JobContext,
    db: Database,
    monkeypatch: pytest.MonkeyPatch,
    filled: dict[str, dict[str, object]],
) -> None:
    class Entry:
        def __init__(self, entry: os.DirEntry[str]) -> None:
            self.name, self.path = entry.name, entry.path
            self.is_symlink, self.is_dir = entry.is_symlink, entry.is_dir
            self.real = entry

        def stat(self, *, follow_symlinks: bool) -> os.stat_result:
            if self.name == "1.mp3":
                raise OSError(errno.EIO, "Input/output error")
            return self.real.stat(follow_symlinks=follow_symlinks)

    look_at = scanner._look_at
    monkeypatch.setattr(
        scanner,
        "_look_at",
        lambda entry, *others: look_at(Entry(entry), *others),  # type: ignore[arg-type]
    )
    result = scan(ctx)
    assert counts(result) == NOTHING
    assert result.errors == tuple(
        ScanError(f"{folder}/1.mp3", "Input/output error") for folder in "abc"
    )
    assert tracks(db) == filled


@pytest.mark.parametrize("returns", [False, True])
def test_the_share_goes_during_the_walk(
    ctx: JobContext, share: Share, filled: dict[str, dict[str, object]], returns: bool
) -> None:
    def before_listing(folder: str) -> None:
        if folder == "b":
            share.unmount()
        elif folder == "c" and returns:
            share.mount()

    share.before_listing = before_listing
    if returns:
        result = scan(ctx)
        assert (result.outcome, counts(result)) == ("finished", NOTHING)
        assert [error.path for error in result.errors] == ["b"]
        assert tracks(ctx.db) == filled
    else:
        assert_away(ctx, filled)


def test_the_share_goes_between_the_walk_and_the_reading(
    ctx: JobContext,
    db: Database,
    music: Path,
    share: Share,
    reads: Reads,
    filled: dict[str, dict[str, object]],
) -> None:
    (music / "b/1.mp3").unlink()
    for number in range(5):
        write_song(music / f"new/{number}.mp3")

    def before(path: str) -> None:
        if path == "new/2.mp3":
            share.unmount()

    reads.before = before
    result = scan(ctx)
    assert result.outcome == "unavailable"
    # What was read before is kept, and nothing is hidden.
    assert counts(result) == (2, 0, 0, 0)
    assert missing(db) == set()
    assert set(tracks(db)) == {*filled, "new/0.mp3", "new/1.mp3"}
    assert reads.take() == ["new/0.mp3", "new/1.mp3", "new/2.mp3"]
    reads.before = lambda path: None
    share.mount()
    result = scan(ctx)
    assert (result.outcome, counts(result)) == ("finished", (5, 0, 0, 1))
    assert reads.take() == ["new/2.mp3", "new/3.mp3", "new/4.mp3"]


def test_the_share_goes_after_the_last_file(
    ctx: JobContext, db: Database, music: Path, share: Share, reads: Reads,
    filled: dict[str, dict[str, object]], monkeypatch: pytest.MonkeyPatch,
) -> None:  # fmt: skip
    (music / "b/1.mp3").unlink()
    write_song(music / "new.mp3")
    real = scanner.content_key

    def last(path: Path, size: int) -> str:
        key = real(path, size)
        share.unmount()
        return key

    monkeypatch.setattr(scanner, "content_key", last)
    assert scan(ctx).outcome == "unavailable"
    assert missing(db) == set()


def test_a_large_loss_has_to_be_seen_twice(
    ctx: JobContext, db: Database, music: Path, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scanner, "LARGE_LOSS", 6)
    for number in range(6):
        write_song(music / f"many/{number}.mp3")
    for number in range(5):
        write_song(music / f"few/{number}.mp3", artist="Sam")
    scan(ctx)
    before = ids(db)
    (music / "many").rename(music.with_name("aside"))
    (music / "many").mkdir()  # an empty mount point below the root

    def lose() -> None:
        result = scan(ctx)
        assert (result.outcome, counts(result)) == ("finished", NOTHING)
        (error,) = result.errors
        assert error.path == ""
        assert "6 of 11 tracks are gone" in error.message
        assert missing(db) == set()

    def restore() -> None:
        (music / "many").rmdir()
        music.with_name("aside").rename(music / "many")

    lose()
    restore()
    result = scan(ctx)
    assert (counts(result), result.errors) == (NOTHING, ())
    # The count starts again.
    (music / "many").rename(music.with_name("aside"))
    (music / "many").mkdir()
    lose()
    result = scan(ctx)
    assert (counts(result), result.errors) == ((0, 0, 0, 6), ())
    restore()
    assert counts(scan(ctx)) == (0, 6, 0, 0)
    assert ids(db) == before
    assert missing(db) == set()
    reads.take()


@pytest.mark.parametrize(("lost", "kept", "limit"), [(5, 4, 6), (6, 6, 6)])
def test_a_smaller_loss_counts_at_once(
    ctx: JobContext,
    db: Database,
    music: Path,
    reads: Reads,
    monkeypatch: pytest.MonkeyPatch,
    lost: int,
    kept: int,
    limit: int,
) -> None:
    monkeypatch.setattr(scanner, "LARGE_LOSS", limit)
    for number in range(lost):
        write_song(music / f"lost/{number}.mp3")
    for number in range(kept):
        write_song(music / f"kept/{number}.mp3", artist="Sam")
    scan(ctx)
    shutil.rmtree(music / "lost")
    assert counts(scan(ctx)) == (0, 0, 0, lost)


def test_a_library_that_is_moved_whole_is_no_loss(
    ctx: JobContext, music: Path, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scanner, "LARGE_LOSS", 1)
    for number in range(5):
        write_song(music / f"old/{number}.mp3")
    scan(ctx)
    (music / "old").rename(music / "new")
    result = scan(ctx)
    assert (counts(result), result.errors) == ((0, 0, 5, 0), ())


# --- Scans in parts ----------------------------------------------------------


def test_a_long_scan_goes_on_in_more_jobs(
    ctx: JobContext,
    db: Database,
    music: Path,
    reads: Reads,
    monkeypatch: pytest.MonkeyPatch,
    filled: dict[str, dict[str, object]],
) -> None:
    monkeypatch.setattr(scanner, "JOB_SECONDS", 0)
    monkeypatch.setattr(scanner, "READ_SECONDS", 0)
    write_song(music / "0/new.mp3")
    write_song(music / "a/1.mp3", title="Changed")
    (music / "a/2.mp3").rename(music / "a/moved.mp3")
    (music / "b/1.mp3").unlink()
    # Retagged and moved. It is known only at the end that nobody else wants the track.
    (music / "b/2.mp3").unlink()
    write_song(music / "b/retagged.mp3", title="2", album="b", track_no=2, padding=3)
    (music / "bad.mp3").write_text("x")
    queue = ctx.jobs
    outcomes = []
    while not outcomes or queue.get("scan", ""):
        with db.write() as conn:
            conn.execute("DELETE FROM jobs")
        result = scan(ctx)
        outcomes.append(result.outcome)
        assert len(outcomes) < 10
        if result.outcome == "partial":
            assert missing(db) == set()
            status = library_status(db, queue)
            assert status.state == "scanning"
            assert status.last_scan is not None
            assert status.last_scan.added == 7  # still the scan before
    assert outcomes == ["partial"] * 4 + ["finished"]
    assert counts(result) == (1, 1, 2, 1)
    assert [error.path for error in result.errors] == ["bad.mp3"]
    assert sorted(reads.take()) == [
        "0/new.mp3", "a/1.mp3", "a/moved.mp3", "b/retagged.mp3", "bad.mp3",
    ]  # fmt: skip
    after = ids(db)
    assert after["a/moved.mp3"] == filled["a/2.mp3"]["id"]
    assert after["b/retagged.mp3"] == filled["b/2.mp3"]["id"]
    assert missing(db) == {"b/1.mp3"}
    assert library_status(db, queue).state == "idle"


def test_errors_over_several_jobs(
    ctx: JobContext, music: Path, share: Share, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A folder is judged by the last walk, and a file is tried once in a scan."""
    monkeypatch.setattr(scanner, "JOB_SECONDS", 0)
    monkeypatch.setattr(scanner, "READ_SECONDS", 0)
    for name in ("a.mp3", "b.mp3", "folder/c.mp3"):
        write_song(music / name)

    def refuse(path: str) -> None:
        if path == "a.mp3":
            raise scanner.UnreadableFile("denied") from PermissionError(errno.EACCES, "denied")

    reads.before = refuse
    share.failing["folder"] = errno.EIO
    result = scan(ctx)
    assert result.outcome == "partial"
    assert [error.path for error in result.errors] == ["a.mp3", "folder"]
    share.failing.clear()
    assert scan(ctx).outcome == "partial"
    result = scan(ctx)
    assert (result.outcome, counts(result)) == ("finished", (2, 0, 0, 0))
    assert result.errors == (ScanError("a.mp3", "denied"),)
    assert reads.take() == ["a.mp3", "b.mp3", "folder/c.mp3"]


def test_pauses_do_not_use_up_the_time(
    ctx: JobContext, music: Path, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = 0.0

    def pause() -> None:
        nonlocal now
        now += 1000

    monkeypatch.setattr(scanner.time, "monotonic", lambda: now)
    for number in range(5):
        write_song(music / f"{number}.mp3")
    assert scan(replace(ctx, pause=pause)).outcome == "finished"

    def slow(path: str) -> None:
        nonlocal now
        now += 400

    for number in range(5):
        write_song(music / f"slow/{number}.mp3", artist="Sam")
    reads.before = slow
    assert counts(scan(replace(ctx, pause=pause))) == (2, 0, 0, 0)  # 800 s is over the limit


def test_a_scan_can_be_cut_off_anywhere(
    ctx: JobContext,
    db: Database,
    music: Path,
    reads: Reads,
    monkeypatch: pytest.MonkeyPatch,
    filled: dict[str, dict[str, object]],
) -> None:
    """Stop at the first pause, then at the second, and so on. The counts add up."""
    monkeypatch.setattr(scanner, "BATCH", 2)
    for number in range(6):
        write_song(music / f"new/{number}.mp3")
    (music / "a").rename(music / "z")
    (music / "b/1.mp3").unlink()
    left = allowed = 0

    def pause() -> None:
        nonlocal left
        with sqlite3.connect(db.path, timeout=0, isolation_level=None) as conn:
            conn.execute("BEGIN IMMEDIATE")  # fails inside a db.write() block
            conn.execute("ROLLBACK")
        conn.close()
        left -= 1
        if left < 0:
            raise JobStopped

    while True:
        allowed += 1
        assert allowed < 200
        left = allowed
        try:
            result = scan(replace(ctx, pause=pause))
            break
        except JobStopped:
            assert missing(db) == set()
    assert allowed > 20
    assert (result.outcome, counts(result)) == ("finished", (6, 0, 2, 1))
    assert len(reads.take()) < 8 + allowed
    after = ids(db)
    assert after["z/1.mp3"] == filled["a/1.mp3"]["id"]


def test_commits_every_200_files(ctx: JobContext, db: Database, music: Path, reads: Reads) -> None:
    for number in range(401):
        write_song(music / f"{number:03}.mp3")
    seen = {}
    reads.before = lambda path: seen.update({path: len(ids(db))}) if path[1:3] == "00" else None
    scan(ctx)
    assert seen == {"000.mp3": 0, "100.mp3": 0, "200.mp3": 200, "300.mp3": 200, "400.mp3": 400}
    assert scanner.BATCH == 200


def test_unchanged_files_are_not_opened(
    ctx: JobContext, db: Database, music: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """15,000 of them. They are links to a few files, which are quicker to make."""
    folders, per_folder = 100, 150
    with db.write() as conn:
        for folder in range(folders):
            (music / f"{folder}").mkdir()
            source = music / f"{folder}/0.mp3"
            source.write_bytes(b"x")
            status = source.stat()
            for number in range(per_folder):
                if number:
                    os.link(source, music / f"{folder}/{number}.mp3")
                make_track(
                    conn,
                    path=f"{folder}/{number}.mp3",
                    size=status.st_size,
                    mtime_ns=status.st_mtime_ns,
                )

    def fail(*args: object, **options: object) -> None:
        raise AssertionError(f"opened {args}")

    with monkeypatch.context() as patch:
        for name in ("builtins.open", "io.open", "os.open", "pathlib.Path.open"):
            patch.setattr(name, fail)
        patch.setattr(scanner, "read_tags", fail)
        patch.setattr(scanner, "content_key", fail)
        result = scan(ctx)
    shutil.rmtree(music)  # pytest would keep it
    assert (result.outcome, counts(result), result.errors) == ("finished", NOTHING, ())
    assert library_status(db, ctx.jobs).track_count == folders * per_folder


# --- When scans run, and the API ---------------------------------------------


def test_what_follows_a_finished_scan(
    ctx: JobContext, music: Path, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scanner, "AFTER_SCAN", ["one", "two"])
    monkeypatch.setattr(scanner, "JOB_SECONDS", 0)
    monkeypatch.setattr(scanner, "READ_SECONDS", 0)
    write_song(music / "a.mp3")
    write_song(music / "b.mp3")
    assert scan(ctx).outcome == "partial"
    assert ctx.jobs.get("one", "") is None
    assert scan(ctx).outcome == "finished"
    for kind in ("one", "two"):
        job = ctx.jobs.get(kind, "")
        assert job is not None
        assert job.priority == 0


def test_moodbars_are_made_after_a_scan(ctx: JobContext, music: Path) -> None:
    write_song(music / "a.mp3")
    assert ctx.jobs.get("moodbar_backfill", "") is None
    scan(ctx)
    assert ctx.jobs.get("moodbar_backfill", "") is not None


def test_every_kind_that_follows_a_scan_has_a_handler() -> None:
    assert set(scanner.AFTER_SCAN) <= set(HANDLERS)


def test_the_api_before_the_first_scan(client: TestClient) -> None:
    response = client.get("/api/library/status")
    assert response.status_code == 200
    assert response.json() == {"state": "idle", "trackCount": 0, "lastScan": None}


def test_the_api(
    client: TestClient, ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    write_song(music / "a.mp3")
    write_song(music / "b.mp3")
    (music / "bad.mp3").write_text("x")
    response = client.post("/api/library/scan")
    assert response.status_code == 202
    assert response.json() == {"state": "scanning", "trackCount": 0, "lastScan": None}
    job = JobQueue(db).claim()
    assert job is not None
    assert (job.kind, job.key) == ("scan", "")
    before = int(time.time())
    scan(ctx)
    assert client.get("/api/library/status").json()["state"] == "scanning"  # the job has not ended
    JobQueue(db).finish(job)
    (music / "b.mp3").unlink()
    answer = client.get("/api/library/status").json()
    finished_at = answer["lastScan"].pop("finishedAt")
    assert before <= finished_at <= time.time()
    assert answer == {
        "state": "idle",
        "trackCount": 2,
        "lastScan": {
            "added": 2,
            "changed": 0,
            "moved": 0,
            "missing": 0,
            "errors": [{"path": "bad.mp3", "message": "damaged audio file"}],
        },
    }
    scan(ctx)
    assert client.get("/api/library/status").json()["trackCount"] == 1  # without missing ones


def test_a_request_needs_the_header(app: object) -> None:
    client = TestClient(app)  # type: ignore[arg-type]
    assert client.post("/api/library/scan").status_code == 403


def test_a_long_list_of_errors_is_cut(
    client: TestClient, ctx: JobContext, music: Path, reads: Reads, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(scans, "_MOST_ERRORS", 2)
    for expected in (1, 2, 3):
        (music / f"{expected}.mp3").write_text("x")
        scan(ctx)
        errors = client.get("/api/library/status").json()["lastScan"]["errors"]
        assert len(errors) == expected
    assert errors[2] == {"path": "", "message": "1 more problems are not listed"}


def test_a_dead_worker_does_not_leave_it_scanning(
    db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    queue = JobQueue(db)
    request_scan(queue)
    states = []
    for _ in range(4):
        with db.write() as conn:
            conn.execute("UPDATE jobs SET run_at = 0")
        assert queue.claim() is not None
        assert library_status(db, queue).state == "scanning"
        queue.recover()  # what the server does after the worker died, and when it starts
        states.append(library_status(db, queue).state)
    assert states == ["scanning", "idle", "idle", "idle"]  # at once, two delays, and given up
    # A request does not wait for the delay.
    request_scan(queue)
    assert queue.claim() is not None
    queue.recover()
    assert queue.claim() is not None
    queue.recover()
    assert queue.claim() is None
    request_scan(queue)
    assert library_status(db, queue).state == "scanning"
    assert queue.claim() is not None


def test_a_request_during_a_scan_scans_once_more(db: Database) -> None:
    queue = JobQueue(db)
    request_scan(queue)
    job = queue.claim()
    assert job is not None
    request_scan(queue)
    request_scan(queue)
    assert queue.claim() is None  # never two at once
    queue.finish(job)
    assert library_status(db, queue).state == "scanning"
    again = queue.claim()
    assert again is not None
    queue.finish(again)
    assert queue.claim() is None


def test_the_timer(db: Database) -> None:
    class Watched(JobQueue):
        looks = 0

        def get(self, kind: str, key: str) -> Job | None:
            self.looks += 1
            return super().get(kind, key)

    queue, watched = JobQueue(db), Watched(db)
    # Long enough to leave the database free now and then. With a slow disk, a timer that writes
    # all the time keeps others waiting for longer than they do.
    timer = ScanTimer(watched, minutes=0.05 / 60)
    timer.stop()  # nothing to stop
    timer.start()
    try:
        for _ in range(3):
            wait_for(lambda: queue.get("scan", ""), "a scan")
            job = queue.claim()
            assert job is not None
            # A scan that takes longer than the interval is not repeated for that. The timer
            # may have looked just before the claim, so that round does not count.
            looks = watched.looks
            wait_for(lambda seen=looks: watched.looks >= seen + 2, "the timer")
            with db.write() as conn:
                conn.execute("UPDATE jobs SET again = 0")
            looks = watched.looks
            wait_for(lambda seen=looks: watched.looks >= seen + 2, "the timer again")
            running = queue.get("scan", "")
            assert running is not None
            assert not running.again
            queue.finish(job)
    finally:
        timer.stop()
    looks = watched.looks
    time.sleep(0.15)
    assert watched.looks == looks


def test_the_timer_survives_a_failing_database(db: Database) -> None:
    class Failing(JobQueue):
        failures = 0

        def add(self, kind: str, key: str, priority: int = 0) -> None:
            if self.failures < 2:
                self.failures += 1
                raise sqlite3.OperationalError("database is locked")
            super().add(kind, key, priority)

    queue = Failing(db)
    timer = ScanTimer(queue, minutes=0.001 / 60)
    timer.start()
    try:
        wait_for(lambda: queue.get("scan", ""), "a scan")
    finally:
        timer.stop()


def test_no_scan_without_a_worker(client: TestClient, db: Database) -> None:
    assert JobQueue(db).get("scan", "") is None


def test_the_application_scans_when_it_starts(settings: Settings, library: Path) -> None:
    """With the real worker process and real files."""
    settings = replace(settings, run_worker=True, music_dir=library, scan_interval_minutes=10_000)
    headers = {"X-Requested-With": "XMLHttpRequest"}
    with TestClient(create_app(settings), headers=headers) as client:

        def finished() -> object:
            answer = client.get("/api/library/status").json()
            return answer["state"] == "idle" and answer["lastScan"]

        wait_for(finished, "the scan at startup")
        answer = client.get("/api/library/status").json()
        assert answer["trackCount"] == answer["lastScan"]["added"] == len(FIXTURES)
        client.post("/api/library/scan")
        wait_for(finished, "the scan on request")
        assert client.get("/api/library/status").json()["lastScan"]["added"] == 0


def test_a_worker_killed_during_a_scan_goes_on(
    db: Database, settings: Settings, library_copy: Path
) -> None:
    settings = replace(settings, music_dir=library_copy)
    queue = JobQueue(db)
    worker = Worker(queue, settings)
    request_scan(queue)
    worker.start()
    try:
        wait_for(lambda: (job := queue.get("scan", "")) and job.state == "running", "the start")
        pid = worker.pid
        assert pid is not None
        os.kill(pid, 9)
        wait_for(lambda: queue.get("scan", "") is None, "the scan")
    finally:
        worker.stop()
    status = library_status(db, queue)
    assert (status.state, status.track_count) == ("idle", len(FIXTURES))
