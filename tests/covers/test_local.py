import os
import shutil
import sqlite3
from collections.abc import Iterator
from contextlib import closing
from pathlib import Path

import pytest
from mutagen.id3 import APIC, ID3
from PIL import Image

from fig.covers import local
from fig.covers import store as store_module
from fig.covers.local import cover_for, set_cover
from fig.covers.store import MOST_BYTES, CoverStore
from fig.db import Database
from fig.locks import exclusive
from tests.covers.images import BLUE, GREEN, RED, picture
from tests.factories import make_track


@pytest.fixture
def music(store: CoverStore) -> Path:
    return store.music_dir


@pytest.fixture
def conn(db: Database) -> Iterator[sqlite3.Connection]:
    with closing(db.connect()) as connection:
        yield connection


@pytest.fixture
def reads(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """The name of every file that is read for a cover."""
    seen: list[str] = []
    for name in ("_read_image", "read_embedded_cover"):
        original = getattr(local, name)

        def counted(path: Path, original=original):  # type: ignore[no-untyped-def]
            seen.append(path.name)
            return original(path)

        monkeypatch.setattr(local, name, counted)
    return seen


def add(conn: sqlite3.Connection, music: Path, path: str, **columns: object) -> int:
    file = music / path
    file.parent.mkdir(parents=True, exist_ok=True)
    if not file.exists():
        file.write_bytes(b"not read unless the track has an embedded cover")
    return make_track(conn, path=path, **columns)


def add_embedded(
    conn: sqlite3.Connection, library: Path, music: Path, path: str, image: bytes
) -> int:
    file = music / path
    file.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy(library / "Alex Band/First Light/01 Morning.mp3", file)
    tags = ID3(file)
    tags.delall("APIC")
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=image))
    tags.save()
    return make_track(conn, path=path, has_embedded_cover=True)


def put(music: Path, path: str, data: bytes) -> None:
    (music / path).parent.mkdir(parents=True, exist_ok=True)
    (music / path).write_bytes(data)


def color(store: CoverStore, hash: str | None) -> tuple[int, int, int] | None:
    if hash is None:
        return None
    with Image.open(store.path(hash, 64)) as image:
        found = image.convert("RGB").getpixel((0, 0))
    return min(
        (RED, GREEN, BLUE), key=lambda c: sum(abs(a - b) for a, b in zip(c, found, strict=True))
    )  # type: ignore


def test_embedded_wins_over_the_folder(
    conn: sqlite3.Connection, store: CoverStore, library: Path, music: Path
) -> None:
    track = add_embedded(conn, library, music, "a/1.mp3", picture(RED))
    put(music, "a/front.png", picture(BLUE))
    assert color(store, cover_for(conn, store, track)) == RED
    row = conn.execute("SELECT source FROM covers").fetchone()
    assert row["source"] == "embedded"


def test_a_broken_embedded_cover_gives_way_to_the_folder(
    conn: sqlite3.Connection, store: CoverStore, library: Path, music: Path, reads: list[str]
) -> None:
    track = add_embedded(conn, library, music, "a/1.mp3", b"broken")
    assert cover_for(conn, store, track) is None
    put(music, "a/cover.png", picture(BLUE))
    assert color(store, cover_for(conn, store, track)) == BLUE
    assert reads == ["1.mp3", "cover.png"]  # the file is not read again for a folder change


@pytest.mark.parametrize(
    ("names", "winner"),
    [
        (["Front.png", "cover.png", "folder.png"], "Front.png"),
        (["my cover art.png", "folder.png", "album.png"], "my cover art.png"),
        (["FOLDER.PNG", "album.png", "big.png"], "FOLDER.PNG"),
        (["album.png", "big.png"], "album.png"),
        (["cover.png", "back cover.png"], "cover.png"),
        (["small.png", "big.png"], "big.png"),
    ],
)
def test_the_folder_image_is_chosen_by_name_and_then_size(
    conn: sqlite3.Connection, store: CoverStore, music: Path, names: list[str], winner: str
) -> None:
    track = add(conn, music, "a/1.flac")
    for name in names:
        # The wanted one is the smallest, except where size decides.
        larger = (name == winner) == (winner == "big.png")
        data = picture(GREEN if name == winner else RED)
        put(music, f"a/{name}", data + bytes(5000 if larger else 0))
    assert color(store, cover_for(conn, store, track)) == GREEN


@pytest.mark.parametrize("extension", ["jpg", "JPEG", "Png", "webp", "gif"])
def test_folder_image_extensions_in_any_case(
    conn: sqlite3.Connection, store: CoverStore, music: Path, extension: str
) -> None:
    track = add(conn, music, "a/1.flac")
    put(music, f"a/x.{extension}", picture(format="PNG"))
    assert cover_for(conn, store, track) is not None


def test_hidden_oversized_and_other_files_are_skipped(
    conn: sqlite3.Connection, store: CoverStore, music: Path, reads: list[str]
) -> None:
    track = add(conn, music, "a/1.flac")
    put(music, "a/.cover.png", picture())
    put(music, "a/cover.bmp", picture(format="BMP"))
    put(music, "a/cover.png", picture())
    os.truncate(music / "a/cover.png", MOST_BYTES + 1)
    (music / "a/folder.png").mkdir()
    (music / "a/front.png").symlink_to("nowhere.png")
    assert cover_for(conn, store, track) is None
    assert reads == []


def test_a_broken_image_gives_way_to_the_next(
    conn: sqlite3.Connection, store: CoverStore, music: Path
) -> None:
    track = add(conn, music, "a/1.flac")
    put(music, "a/front.png", b"broken")
    put(music, "a/cover.png", picture(0, (8000, 6300), mode="1"))
    put(music, "a/other.png", picture(GREEN))
    assert color(store, cover_for(conn, store, track)) == GREEN


@pytest.mark.parametrize("disc", ["CD1", "cd 2", "Disc 2", "disk_03", "DVD-1", "Disc 1 - Live"])
def test_a_disc_folder_looks_in_its_parent(
    conn: sqlite3.Connection, store: CoverStore, music: Path, disc: str
) -> None:
    track = add(conn, music, f"album/{disc}/1.flac")
    put(music, "album/cover.png", picture(BLUE))
    assert color(store, cover_for(conn, store, track)) == BLUE
    put(music, f"album/{disc}/x.png", picture(GREEN))
    assert color(store, cover_for(conn, store, track)) == GREEN  # its own come first


@pytest.mark.parametrize("folder", ["CDs", "Discovery", "live"])
def test_another_folder_does_not_look_in_its_parent(
    conn: sqlite3.Connection, store: CoverStore, music: Path, folder: str
) -> None:
    track = add(conn, music, f"album/{folder}/1.flac")
    put(music, "album/cover.png", picture())
    assert cover_for(conn, store, track) is None


def test_100_tracks_of_an_album_read_the_folder_image_once(
    conn: sqlite3.Connection, store: CoverStore, music: Path, reads: list[str]
) -> None:
    tracks = [add(conn, music, f"a/{i}.flac") for i in range(100)]
    put(music, "a/cover.png", picture())
    found = {cover_for(conn, store, track) for track in tracks * 2}
    assert len(found) == 1 and None not in found
    assert reads == ["cover.png"]


def test_a_new_or_changed_folder_image_is_noticed(
    conn: sqlite3.Connection, store: CoverStore, music: Path, reads: list[str]
) -> None:
    track = add(conn, music, "a/1.flac")
    assert cover_for(conn, store, track) is None
    assert cover_for(conn, store, track) is None
    put(music, "a/x.png", picture(RED))
    assert color(store, cover_for(conn, store, track)) == RED
    put(music, "a/x.png", picture(BLUE))
    os.utime(music / "a/x.png", ns=(1, 1))
    assert color(store, cover_for(conn, store, track)) == BLUE
    (music / "a/x.png").unlink()
    assert cover_for(conn, store, track) is None
    assert reads == ["x.png", "x.png"]


def test_no_cover_is_remembered(
    conn: sqlite3.Connection, store: CoverStore, library: Path, music: Path, reads: list[str]
) -> None:
    track = add_embedded(conn, library, music, "a/1.mp3", b"broken")
    put(music, "a/x.png", b"broken too")
    for _ in range(3):
        assert cover_for(conn, store, track) is None
    assert reads == ["1.mp3", "x.png"]
    written = conn.total_changes
    cover_for(conn, store, track)
    assert conn.total_changes == written  # nothing is written while nothing changes


def test_a_rescanned_file_is_read_again(
    conn: sqlite3.Connection, store: CoverStore, library: Path, music: Path
) -> None:
    track = add_embedded(conn, library, music, "a/1.mp3", picture(RED))
    cover_for(conn, store, track)
    tags = ID3(music / "a/1.mp3")
    tags.delall("APIC")
    tags.add(APIC(encoding=3, mime="image/png", type=3, desc="", data=picture(BLUE)))
    tags.save()
    assert color(store, cover_for(conn, store, track)) == RED  # until the scanner sees it
    conn.execute("UPDATE tracks SET content_key = 'new' WHERE id = ?", (track,))
    assert color(store, cover_for(conn, store, track)) == BLUE


def test_deleted_store_files_are_made_again(
    conn: sqlite3.Connection, store: CoverStore, music: Path
) -> None:
    track = add(conn, music, "a/1.flac")
    put(music, "a/cover.png", picture())
    hash = cover_for(conn, store, track)
    shutil.rmtree(store.root)
    assert cover_for(conn, store, track) == hash
    assert hash is not None and store.has(hash)


def test_a_missing_track_shows_its_stored_cover(
    conn: sqlite3.Connection, store: CoverStore, music: Path, reads: list[str]
) -> None:
    track = add(conn, music, "a/1.flac")
    put(music, "a/cover.png", picture())
    hash = cover_for(conn, store, track)
    shutil.rmtree(music / "a")
    conn.execute("UPDATE tracks SET missing_since = 1 WHERE id = ?", (track,))
    assert cover_for(conn, store, track) == hash
    assert reads == ["cover.png"]


def test_an_unavailable_library_changes_nothing(
    conn: sqlite3.Connection, store: CoverStore, library: Path, music: Path
) -> None:
    folder = add(conn, music, "one.flac")
    embedded = add_embedded(conn, library, music, "two.mp3", picture(RED))
    unseen = add(conn, music, "three.flac")
    put(music, "cover.png", picture(BLUE))
    before = cover_for(conn, store, folder), cover_for(conn, store, embedded)
    shutil.rmtree(music)
    music.mkdir()  # an empty mount point
    assert (cover_for(conn, store, folder), cover_for(conn, store, embedded)) == before
    assert cover_for(conn, store, unseen) is None
    assert conn.execute("SELECT count(*) FROM covers").fetchone()[0] == 2


@pytest.mark.parametrize("what", ["read_embedded_cover", "_read_image"])
def test_a_read_error_is_not_remembered(
    conn: sqlite3.Connection,
    store: CoverStore,
    library: Path,
    music: Path,
    monkeypatch: pytest.MonkeyPatch,
    what: str,
) -> None:
    if what == "_read_image":
        track = add(conn, music, "a/1.flac")
        put(music, "a/cover.png", picture(RED))
    else:
        track = add_embedded(conn, library, music, "a/1.mp3", picture(RED))

    def fail(path: Path) -> bytes:
        if what == "_read_image":
            raise OSError("the share went away")
        raise local.UnreadableFile("read error") from OSError()

    with monkeypatch.context() as patched:
        patched.setattr(local, what, fail)
        assert cover_for(conn, store, track) is None
    assert color(store, cover_for(conn, store, track)) == RED


def test_symbolic_links_do_not_leave_the_library(
    conn: sqlite3.Connection,
    store: CoverStore,
    library: Path,
    music: Path,
    tmp_path: Path,
    reads: list[str],
) -> None:
    outside = tmp_path / "outside"
    add_embedded(conn, library, outside, "song.mp3", picture(RED))
    put(outside, "cover.png", picture(RED))
    (music / "linked").symlink_to(outside)
    (music / "a").mkdir()
    (music / "a/cover.png").symlink_to(outside / "cover.png")
    (music / "a/1.mp3").symlink_to(outside / "song.mp3")
    for path in ("linked/song.mp3", "a/1.mp3"):
        track = make_track(conn, path=path, has_embedded_cover=True)
        assert cover_for(conn, store, track) is None
    assert reads == []


def test_symbolic_links_inside_the_library_work(
    conn: sqlite3.Connection, store: CoverStore, music: Path
) -> None:
    track = add(conn, music, "a/1.flac")
    put(music, "art/x.png", picture())
    (music / "a/cover.png").symlink_to("../art/x.png")
    assert cover_for(conn, store, track) is not None


def test_a_fetched_cover_stays_until_the_folder_gets_one(
    conn: sqlite3.Connection, store: CoverStore, music: Path
) -> None:
    track = add(conn, music, "a/1.flac")
    assert cover_for(conn, store, track) is None
    fetched = store.put(picture(RED))
    set_cover(conn, track, fetched, "coverartarchive")
    assert cover_for(conn, store, track) == fetched
    put(music, "a/x.png", b"broken")  # the folder changed, but offers nothing
    assert cover_for(conn, store, track) == fetched
    put(music, "a/cover.png", picture(BLUE))
    assert color(store, cover_for(conn, store, track)) == BLUE
    set_cover(conn, track, fetched, "coverartarchive")  # a fetch that finished late
    assert color(store, cover_for(conn, store, track)) == BLUE


def test_a_cover_set_before_any_look_gives_way_to_a_local_one(
    conn: sqlite3.Connection, store: CoverStore, music: Path
) -> None:
    track = add(conn, music, "a/1.flac")
    set_cover(conn, track, store.put(picture(RED)), "coverartarchive")
    put(music, "a/x.png", picture(BLUE))
    assert color(store, cover_for(conn, store, track)) == BLUE


def test_an_unknown_track_has_no_cover(conn: sqlite3.Connection, store: CoverStore) -> None:
    assert cover_for(conn, store, 999) is None


@pytest.mark.parametrize("embedded", [True, False], ids=["embedded", "folder"])
def test_nothing_is_concluded_while_another_process_decodes(
    conn: sqlite3.Connection,
    store: CoverStore,
    library: Path,
    music: Path,
    reads: list[str],
    monkeypatch: pytest.MonkeyPatch,
    embedded: bool,
) -> None:
    if embedded:
        track = add_embedded(conn, library, music, "a/1.mp3", picture(RED))
    else:
        track = add(conn, music, "a/1.mp3")
        put(music, "a/cover.png", picture(RED))
        put(music, "a/other.png", picture(BLUE))
    monkeypatch.setattr(store_module, "DECODE_WAIT", 0.02)
    with exclusive(store._decoding, 0):
        assert cover_for(conn, store, track) is None
    assert len(reads) == 1  # the other image would have to wait as well
    assert color(store, cover_for(conn, store, track)) == RED
