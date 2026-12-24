import hashlib
import shutil
from pathlib import Path

import pytest

from fig.db import Database
from fig.jobs.worker import JobContext
from fig.library.identity import content_key
from fig.library.scanner import scan
from tests.library.songs import Reads, counts, ids, missing, tracks, write_song

EDGE = 64 * 1024


def test_the_key_is_the_size_and_both_ends(tmp_path: Path) -> None:
    file = tmp_path / "a"
    data = b"a" * EDGE + b"middle" + b"z" * EDGE
    file.write_bytes(data)
    size = len(data).to_bytes(8, "little")
    expected = hashlib.blake2b(size + data[:EDGE] + data[-EDGE:], digest_size=32).hexdigest()
    assert content_key(file, len(data)) == expected
    file.write_bytes(data.replace(b"middle", b"MIDDLE"))
    assert content_key(file, len(data)) == expected
    for other in (data + b"z", b"b" + data[1:], data[:-1] + b"y"):
        file.write_bytes(other)
        assert content_key(file, len(other)) != expected


def test_the_key_of_a_small_and_an_empty_file(tmp_path: Path) -> None:
    file = tmp_path / "a"
    keys = set()
    for data in (b"", b"a", b"aa", b"ab"):
        file.write_bytes(data)
        keys.add(content_key(file, len(data)))
    assert len(keys) == 4


def test_a_renamed_folder_keeps_its_tracks(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    for number in range(3):
        write_song(music / f"old/{number}.mp3", artist="Alex", album="A", track_no=number)
    scan(ctx)
    with db.write() as conn:
        conn.execute("UPDATE tracks SET added_at = 5")
    before = ids(db)
    (music / "old").rename(music / "new")
    assert counts(scan(ctx)) == (0, 0, 3, 0)
    assert ids(db) == {path.replace("old", "new"): i for path, i in before.items()}
    assert missing(db) == set()
    rows = tracks(db, "directory, added_at").values()
    assert {(row["directory"], row["added_at"]) for row in rows} == {("new", 5)}


def test_a_file_can_move_long_after_it_went_missing(
    ctx: JobContext, db: Database, music: Path, reads: Reads, tmp_path: Path
) -> None:
    write_song(music / "a.mp3")
    write_song(music / "b.mp3")
    scan(ctx)
    before = ids(db)
    shutil.move(music / "a.mp3", tmp_path / "aside")
    assert counts(scan(ctx)) == (0, 0, 0, 1)
    shutil.move(tmp_path / "aside", music / "c.mp3")
    assert counts(scan(ctx)) == (0, 0, 1, 0)
    assert ids(db) == {"b.mp3": before["b.mp3"], "c.mp3": before["a.mp3"]}
    assert missing(db) == set()


def test_identical_files_never_merge(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    write_song(music / "a.mp3", title="Same")
    scan(ctx)
    # A copy, while the first is still there.
    shutil.copy2(music / "a.mp3", music / "b.mp3")
    assert counts(scan(ctx)) == (1, 0, 0, 0)
    before = ids(db)
    # Both move at once. Nothing tells which is which.
    (music / "a.mp3").rename(music / "c.mp3")
    (music / "b.mp3").rename(music / "d.mp3")
    assert counts(scan(ctx)) == (2, 0, 0, 2)
    after = ids(db)
    assert {after["a.mp3"], after["b.mp3"]} == set(before.values())
    assert len(set(after.values())) == 4
    assert missing(db) == {"a.mp3", "b.mp3"}


def test_one_of_two_copies_takes_over_one_track(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    write_song(music / "a.mp3")
    scan(ctx)
    before = ids(db)
    shutil.copy2(music / "a.mp3", music / "c.mp3")
    (music / "a.mp3").rename(music / "b.mp3")
    assert counts(scan(ctx)) == (1, 0, 1, 0)
    assert ids(db)["b.mp3"] == before["a.mp3"]


def test_a_moved_and_retagged_file_is_matched_by_its_tags(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    song = {"title": "One", "artist": "Alex", "album": "A", "track_no": 1}
    write_song(music / "a.mp3", **song, length_ms=10_000, genre="Rock")
    write_song(music / "z.mp3")
    scan(ctx)
    before = ids(db)
    (music / "a.mp3").unlink()
    write_song(music / "b.mp3", **song, length_ms=12_000, genre="Jazz")
    assert counts(scan(ctx)) == (0, 0, 1, 0)
    assert ids(db)["b.mp3"] == before["a.mp3"]
    assert tracks(db, "genre")["b.mp3"]["genre"] == "Jazz"


@pytest.mark.parametrize(
    "difference",
    [{"length_ms": 12_001}, {"length_ms": None}, {"track_no": 2}, {"track_no": None},
     {"album": "B"}, {"title": "Two"}, {"artist": "Sam"}],
)  # fmt: skip
def test_other_tags_make_a_new_track(
    ctx: JobContext, music: Path, reads: Reads, difference: dict[str, object]
) -> None:
    song: dict[str, object] = {
        "title": "One", "artist": "Alex", "album": "A", "track_no": 1, "length_ms": 10_000,
    }  # fmt: skip
    write_song(music / "a.mp3", **song)
    write_song(music / "z.mp3")
    scan(ctx)
    (music / "a.mp3").unlink()
    write_song(music / "b.mp3", **(song | difference))
    assert counts(scan(ctx)) == (1, 0, 0, 1)


def test_a_file_without_an_artist_is_not_matched_by_its_name(
    ctx: JobContext, music: Path, reads: Reads
) -> None:
    write_song(music / "a/01.mp3", artist="")
    write_song(music / "z.mp3")
    scan(ctx)
    shutil.rmtree(music / "a")
    write_song(music / "b/01.mp3", artist="", padding=1)
    assert counts(scan(ctx)) == (1, 0, 0, 1)


def test_a_retagged_file_with_two_old_tracks_is_new(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    for number in (1, 2):
        write_song(music / f"old{number}.mp3", title="Same", padding=number)
    write_song(music / "z.mp3")
    scan(ctx)
    for number in (1, 2):
        (music / f"old{number}.mp3").unlink()
    write_song(music / "new.mp3", title="Same", padding=3)
    assert counts(scan(ctx)) == (1, 0, 0, 2)
    assert missing(db) == {"old1.mp3", "old2.mp3"}


def test_two_retagged_files_with_one_old_track_are_new(
    ctx: JobContext, music: Path, reads: Reads
) -> None:
    write_song(music / "old.mp3", title="Same")
    write_song(music / "z.mp3")
    scan(ctx)
    (music / "old.mp3").unlink()
    for number in (1, 2):
        write_song(music / f"new{number}.mp3", title="Same", padding=number)
    assert counts(scan(ctx)) == (2, 0, 0, 1)


def test_the_same_content_goes_before_the_same_tags(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    """Even when the file with the same tags is read first, and in another batch."""
    write_song(music / "old.mp3", title="Same")
    write_song(music / "z.mp3")
    scan(ctx)
    before = ids(db)
    write_song(music / "a.mp3", title="Same", padding=1)
    (music / "old.mp3").rename(music / "b.mp3")
    assert counts(scan(ctx)) == (1, 0, 1, 0)
    assert ids(db)["b.mp3"] == before["old.mp3"]


def test_empty_files_are_not_the_same_file(
    ctx: JobContext, db: Database, music: Path, reads: Reads
) -> None:
    write_song(music / "a.mp3")
    write_song(music / "z.mp3")
    scan(ctx)
    (music / "a.mp3").write_bytes(b"")
    scan(ctx)
    assert tracks(db, "read_error")["a.mp3"]["read_error"]
    (music / "a.mp3").unlink()
    (music / "b.mp3").write_bytes(b"")
    assert counts(scan(ctx)) == (0, 0, 0, 1)
    assert "b.mp3" not in ids(db)
