"""Choosing a cover for an album, and what becomes of the choice."""

import os
import sqlite3
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from hashlib import sha256
from pathlib import Path
from shutil import rmtree

import pytest

from fig.config import Settings
from fig.covers import chosen
from fig.covers.chosen import UnknownTrack, choose_cover, forget_cover, settle_choices
from fig.covers.local import cover_for, set_cover
from fig.covers.store import BadImage, CoverStore
from fig.db import Database
from fig.jobs.worker import JobContext
from fig.library import scanner
from fig.library.compilations import recompute_compilations
from tests.covers.images import BLUE, GREEN, RED, picture
from tests.factories import make_track
from tests.library.songs import ids, read_song, write_song

ONE, TWO = picture(RED), picture(BLUE)
HASH_ONE, HASH_TWO = sha256(ONE).hexdigest(), sha256(TWO).hexdigest()


@pytest.fixture
def conn(db: Database) -> Iterator[sqlite3.Connection]:
    with closing(db.connect()) as connection:
        yield connection


def song(conn: sqlite3.Connection, path: str, **columns: object) -> int:
    return make_track(conn, path=path, **{"album": "Record", "artist": "Band", **columns})


def originals(store: CoverStore) -> set[str]:
    folder = store.root.parent / "chosen-covers"
    return {path.name for path in folder.iterdir()} if folder.exists() else set()


def carried(conn: sqlite3.Connection) -> dict[int, str]:
    return {row["track_id"]: row["hash"] for row in conn.execute("SELECT * FROM chosen_covers")}


def retag(conn: sqlite3.Connection, track_id: int, **columns: object) -> None:
    names = ", ".join(f"{name} = ?" for name in columns)
    conn.execute(f"UPDATE tracks SET {names} WHERE id = ?", [*columns.values(), track_id])  # noqa: S608


def test_it_wins_over_the_folder_and_a_provider(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    folder = store.music_dir / "a"
    folder.mkdir()
    (folder / "1.flac").write_bytes(b"audio")
    track = song(conn, "a/1.flac")
    set_cover(conn, track, store.put(picture(GREEN)), "coverartarchive")
    assert choose_cover(conn, store, track, ONE) == HASH_ONE
    assert cover_for(conn, store, track) == HASH_ONE
    (folder / "cover.png").write_bytes(TWO)
    assert cover_for(conn, store, track) == HASH_ONE
    assert forget_cover(conn, store, track) == HASH_TWO
    assert cover_for(conn, store, track) == HASH_TWO


def test_a_fetched_cover_is_back_after_a_choice_is_forgotten(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    track = song(conn, "a/1.flac")
    fetched = store.put(picture(GREEN))
    set_cover(conn, track, fetched, "coverartarchive")
    choose_cover(conn, store, track, ONE)
    set_cover(conn, track, fetched, "coverartarchive")  # a lookup that ends just now
    assert cover_for(conn, store, track) == HASH_ONE
    assert forget_cover(conn, store, track) == fetched


def test_it_is_for_every_song_of_the_album_and_no_other(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    first, second = song(conn, "a/1.flac"), song(conn, "b/2.flac")
    gone = song(conn, "a/3.flac", missing_since=5)
    others = [
        song(conn, "a/4.flac", album="Else"),
        song(conn, "c/5.flac", artist="Others"),
        song(conn, "a/6.flac", album=""),
    ]
    choose_cover(conn, store, second, ONE)
    assert carried(conn) == dict.fromkeys([first, second, gone], HASH_ONE)
    assert {cover_for(conn, store, track) for track in (first, second, gone)} == {HASH_ONE}
    assert {cover_for(conn, store, track) for track in others} == {None}


def test_a_song_without_an_album_is_alone(conn: sqlite3.Connection, store: CoverStore) -> None:
    one, two = song(conn, "a/1.flac", album=""), song(conn, "a/2.flac", album="")
    choose_cover(conn, store, one, ONE)
    assert (cover_for(conn, store, one), cover_for(conn, store, two)) == (HASH_ONE, None)
    assert forget_cover(conn, store, one) is None
    assert carried(conn) == {}


def test_a_scan_keeps_the_choice(
    db: Database, settings: Settings, store: CoverStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """New folder image, new song by a guest, moved folder, and edited tags."""
    monkeypatch.setattr(scanner, "read_tags", read_song)
    monkeypatch.setattr(scanner, "AFTER_SCAN", [])
    ctx = JobContext(db, settings)
    music = settings.music_dir
    write_song(music / "a/1.flac", artist="Alex", album="Record")
    write_song(music / "a/2.flac", artist="Alex", album="Record")
    write_song(music / "z/9.flac", artist="Alex", album="Another")
    scanner.run_scan(ctx, "")

    def covers() -> dict[str, str | None]:
        with closing(db.connect()) as conn:
            return {
                path: cover_for(conn, store, int(str(track))) for path, track in ids(db).items()
            }

    with closing(db.connect()) as conn:
        choose_cover(conn, store, int(str(ids(db)["a/1.flac"])), ONE)
    (music / "a/front.png").write_bytes(TWO)
    write_song(music / "a/3.flac", artist="Sam", album="Record")
    scanner.run_scan(ctx, "")
    with db.read() as conn:
        assert conn.execute("SELECT sum(compilation_effective) FROM tracks").fetchone()[0] == 3
    expected = {"a/1.flac": HASH_ONE, "a/2.flac": HASH_ONE, "a/3.flac": HASH_ONE, "z/9.flac": None}
    assert covers() == expected

    with closing(db.connect()) as conn:
        settle_choices(conn, store)
    (music / "a").rename(music / "b")
    scanner.run_scan(ctx, "")
    write_song(music / "b/3.flac", artist="Sam", album="Solo Record", padding=1)
    scanner.run_scan(ctx, "")
    assert covers() == {path.replace("a/", "b/"): hash for path, hash in expected.items()}


def test_the_latest_of_two_choices_in_an_album_wins_for_all(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    old, stays = song(conn, "a/1.flac"), song(conn, "a/2.flac")
    new = song(conn, "b/1.flac", album="Other")
    choose_cover(conn, store, old, ONE)
    choose_cover(conn, store, new, TWO)
    retag(conn, new, album="Record")
    assert {cover_for(conn, store, track) for track in (old, stays, new)} == {HASH_TWO}
    settle_choices(conn, store)
    assert carried(conn) == dict.fromkeys([old, stays, new], HASH_TWO)
    assert originals(store) == {HASH_TWO}
    forget_cover(conn, store, old)
    assert carried(conn) == {}


def test_a_song_that_leaves_takes_the_choice_along_and_the_album_keeps_it(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    leaves, stays = song(conn, "a/1.flac"), song(conn, "a/2.flac")
    choose_cover(conn, store, stays, ONE)
    retag(conn, leaves, album="Other")
    settle_choices(conn, store)
    choose_cover(conn, store, stays, TWO)
    assert (cover_for(conn, store, leaves), cover_for(conn, store, stays)) == (HASH_ONE, HASH_TWO)
    assert originals(store) == {HASH_ONE, HASH_TWO}


def test_a_later_song_carries_the_choice_after_a_scan(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    choose_cover(conn, store, song(conn, "a/1.flac"), ONE)
    later = song(conn, "a/2.flac")
    settle_choices(conn, store)
    retag(conn, later, album="Other")
    assert cover_for(conn, store, later) == HASH_ONE


@pytest.mark.parametrize("then", ["forget", "choose"])
def test_a_song_that_comes_back_brings_no_older_choice(
    conn: sqlite3.Connection, store: CoverStore, then: str
) -> None:
    """The album became a compilation while the song was gone, so the two differ in artist."""
    here, gone = song(conn, "a/1.flac"), song(conn, "a/2.flac")
    choose_cover(conn, store, here, ONE)
    retag(conn, gone, missing_since=5)
    song(conn, "a/3.flac", artist="Guest")
    song(conn, "a/4.flac", artist="Sam")
    recompute_compilations(conn)
    flags = conn.execute("SELECT id, compilation_effective FROM tracks ORDER BY id").fetchall()
    assert [row[1] for row in flags] == [1, 0, 1, 1]

    if then == "choose":
        choose_cover(conn, store, here, TWO)
    forget_cover(conn, store, here)
    retag(conn, gone, missing_since=None)
    recompute_compilations(conn)
    assert cover_for(conn, store, gone) is None
    assert cover_for(conn, store, here) is None
    assert originals(store) == set()


def test_a_missing_album_keeps_its_choice(conn: sqlite3.Connection, store: CoverStore) -> None:
    track = song(conn, "a/1.flac")
    choose_cover(conn, store, track, ONE)
    retag(conn, track, missing_since=5)
    settle_choices(conn, store)
    assert cover_for(conn, store, track) == HASH_ONE
    retag(conn, track, missing_since=None)
    assert cover_for(conn, store, track) == HASH_ONE


def test_the_covers_are_rebuilt_from_the_original(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    track = song(conn, "a/1.flac")
    choose_cover(conn, store, track, ONE)
    assert store.original(HASH_ONE).read_bytes() == ONE
    rmtree(store.root)
    assert cover_for(conn, store, track) == HASH_ONE
    assert store.has(HASH_ONE)


@pytest.mark.parametrize("damage", ["gone", "changed"])
def test_without_a_good_original_the_automatic_cover_shows(
    conn: sqlite3.Connection, store: CoverStore, damage: str
) -> None:
    track = song(conn, "a/1.flac")
    choose_cover(conn, store, track, ONE)
    rmtree(store.root)
    if damage == "gone":
        store.original(HASH_ONE).unlink()
    else:
        store.original(HASH_ONE).write_bytes(TWO)
    assert cover_for(conn, store, track) is None
    store.original(HASH_ONE).write_bytes(ONE)  # such as from a backup
    assert cover_for(conn, store, track) == HASH_ONE


def test_an_original_goes_when_nothing_uses_it(conn: sqlite3.Connection, store: CoverStore) -> None:
    one, two = song(conn, "a/1.flac"), song(conn, "b/1.flac", album="Other")
    choose_cover(conn, store, one, ONE)
    choose_cover(conn, store, two, ONE)
    forget_cover(conn, store, one)
    assert originals(store) == {HASH_ONE}  # the other album has it too
    choose_cover(conn, store, two, TWO)
    assert originals(store) == {HASH_TWO}
    forget_cover(conn, store, two)
    assert originals(store) == set()


def test_choosing_the_same_image_again_keeps_it(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    track = song(conn, "a/1.flac")
    for _ in range(2):
        choose_cover(conn, store, track, ONE)
    assert originals(store) == {HASH_ONE}


@pytest.mark.parametrize(
    ("data", "error"),
    [
        (b"some text", BadImage),
        (b"", BadImage),
        (ONE[:60], BadImage),
        (picture(0, (8000, 6300), mode="1"), BadImage),
    ],
    ids=["text", "empty", "cut off", "over 50 megapixels"],
)
def test_a_bad_image_changes_nothing(
    conn: sqlite3.Connection, store: CoverStore, data: bytes, error: type[Exception]
) -> None:
    track = song(conn, "a/1.flac")
    choose_cover(conn, store, track, ONE)
    with pytest.raises(error):
        choose_cover(conn, store, track, data)
    assert cover_for(conn, store, track) == HASH_ONE
    assert originals(store) == {HASH_ONE}


def test_an_unknown_track(conn: sqlite3.Connection, store: CoverStore) -> None:
    with pytest.raises(UnknownTrack):
        choose_cover(conn, store, 99, ONE)
    with pytest.raises(UnknownTrack):
        forget_cover(conn, store, 99)
    assert originals(store) == set()
    assert not conn.in_transaction


def test_a_crash_before_the_row_is_written_changes_nothing(
    conn: sqlite3.Connection, store: CoverStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    track = song(conn, "a/1.flac")
    choose_cover(conn, store, track, ONE)
    with monkeypatch.context() as patch:

        def crash(*args: object) -> None:
            CoverStore.keep_original(store, *args)  # type: ignore[arg-type]
            raise KeyboardInterrupt

        patch.setattr(store, "keep_original", crash)
        with pytest.raises(KeyboardInterrupt):
            choose_cover(conn, store, track, TWO)
    assert cover_for(conn, store, track) == HASH_ONE
    assert originals(store) == {HASH_ONE, HASH_TWO}
    settle_choices(conn, store)
    assert originals(store) == {HASH_ONE}


def test_only_old_temporary_files_are_cleaned_up(
    conn: sqlite3.Connection, store: CoverStore
) -> None:
    old, fresh = store.write_original(ONE), store.write_original(TWO)
    hour_ago = time.time() - 3700
    os.utime(old, (hour_ago, hour_ago))
    (store.originals / "note.txt").write_text("not ours")
    settle_choices(conn, store)
    assert originals(store) == {fresh.name, "note.txt"}


def test_a_failed_clean_up_does_not_undo_the_choice(
    conn: sqlite3.Connection, store: CoverStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(used: object) -> None:
        raise PermissionError

    monkeypatch.setattr(store, "delete_originals_except", fail)
    track = song(conn, "a/1.flac")
    assert choose_cover(conn, store, track, ONE) == HASH_ONE
    assert cover_for(conn, store, track) == HASH_ONE


def test_many_requests_at_once_leave_one_choice(db: Database, store: CoverStore) -> None:
    with closing(db.connect()) as conn:
        tracks = [song(conn, f"a/{i}.flac") for i in range(4)]
    images = [picture((i * 30, 0, 0)) for i in range(8)]

    def act(i: int) -> None:
        with closing(db.connect()) as conn:
            if i % 5 == 4:
                forget_cover(conn, store, tracks[i % 4])
            else:
                choose_cover(conn, store, tracks[i % 4], images[i % 8])

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(act, range(39)))
        list(pool.map(lambda i: act(i * 5), range(8)))  # only choices, so that one is left
    with closing(db.connect()) as conn:
        found = carried(conn)
        assert sorted(found) == tracks
        assert len(set(found.values())) == 1
        assert originals(store) == set(found.values())
        assert {cover_for(conn, store, track) for track in tracks} == set(found.values())


def test_the_music_folder_is_not_written_to(
    conn: sqlite3.Connection, store: CoverStore, settings: Settings
) -> None:
    folder: Path = settings.music_dir / "a"
    folder.mkdir()
    (folder / "1.flac").write_bytes(b"audio")
    track = song(conn, "a/1.flac")
    folder.chmod(0o500)
    try:
        choose_cover(conn, store, track, ONE)
        forget_cover(conn, store, track)
        chosen.settle_choices(conn, store)
    finally:
        folder.chmod(0o700)
    assert [path.name for path in settings.music_dir.rglob("*")] == ["a", "1.flac"]
