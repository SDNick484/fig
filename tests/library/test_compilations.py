from pathlib import Path

from fig.db import Database
from fig.jobs.worker import JobContext
from fig.library.compilations import recompute_compilations
from fig.library.scanner import scan
from tests.factories import make_track
from tests.library.songs import Reads, tracks, write_song


def flags(db: Database) -> dict[str, tuple[object, object]]:
    rows = tracks(db, "compilation_detected, compilation_effective")
    return {
        path: (row["compilation_detected"], row["compilation_effective"])
        for path, row in rows.items()
    }


def test_the_rule(db: Database) -> None:
    rows: list[tuple[str, dict[str, object]]] = [
        ("mixed/1", {"album": "A", "artist": "Alex"}),
        ("mixed/2", {"album": "A", "artist": "Sam"}),
        ("mixed/other", {"album": "B", "artist": "Sam"}),
        ("same/1", {"album": "A", "artist": "Alex", "album_artist": "Band"}),
        ("same/2", {"album": "A", "artist": "Sam", "album_artist": "Band"}),
        ("apart/x/1", {"album": "A", "artist": "Alex"}),
        ("apart/y/1", {"album": "A", "artist": "Sam"}),
        ("tag/1", {"album": "A", "artist": "Alex", "compilation_tag": True}),
        ("noalbum/1", {"artist": "Alex", "compilation_tag": True}),
        ("noalbum/2", {"artist": "Sam"}),
        ("noartist/1", {"album": "A"}),
        ("noartist/2", {"album": "A", "artist": "Sam"}),
        ("away/1", {"album": "A", "artist": "Alex"}),
        ("away/2", {"album": "A", "artist": "Sam", "missing_since": 1}),
    ]
    with db.write() as conn:
        for path, values in rows:
            # Wrong flags, to see that they are put right.
            make_track(
                conn, path=path, **values, compilation_detected=True, compilation_effective=False
            )
        assert recompute_compilations(conn) == 13
        assert recompute_compilations(conn) == 0
    expected = dict.fromkeys((path for path, _ in rows), (0, 0))
    expected["mixed/1"] = expected["mixed/2"] = (1, 1)
    expected["tag/1"] = (0, 1)
    expected["away/2"] = (1, 0)  # missing, and left alone
    assert flags(db) == expected


def test_one_pass_that_writes_only_changed_rows(db: Database) -> None:
    with db.write() as conn:
        for number in range(40):
            make_track(conn, path=f"{number // 2}/{number}", album="A", artist=f"{number}")
        statements: list[str] = []
        conn.set_trace_callback(statements.append)
        assert recompute_compilations(conn) == 40
        assert len(statements) == 1
        conn.execute("UPDATE tracks SET artist = 'x', effective_album_artist = 'x' WHERE id <= 2")
        assert recompute_compilations(conn) == 2


def test_scans_keep_it_up_to_date(ctx: JobContext, db: Database, music: Path, reads: Reads) -> None:
    write_song(music / "a/1.mp3", album="A", artist="Alex")
    write_song(music / "a/2.mp3", album="A", artist="Alex")
    scan(ctx)
    assert set(flags(db).values()) == {(0, 0)}
    # A changed file.
    write_song(music / "a/2.mp3", album="A", artist="Jordan")
    scan(ctx)
    assert set(flags(db).values()) == {(1, 1)}
    # A deleted file.
    (music / "a/2.mp3").unlink()
    scan(ctx)
    assert flags(db)["a/1.mp3"] == (0, 0)
    # A file that returns, although nothing is read.
    write_song(music / "a/2.mp3", album="A", artist="Jordan")
    scan(ctx)
    assert set(flags(db).values()) == {(1, 1)}
    # A file that moves out.
    (music / "a/2.mp3").rename(music / "2.mp3")
    scan(ctx)
    assert set(flags(db).values()) == {(0, 0)}
