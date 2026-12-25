"""scripts/measure_similar.py, on made-up libraries."""

import json
import re
import shutil
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

import numpy as np
import pytest

from fig.db import MIGRATIONS, Database, migrate
from fig.providers.listenbrainz_artists import PROVIDER
from fig.similar.artists import queries
from fig.similar.load import load_library, load_listener
from fig.similar.score import Matches
from scripts import measure_similar
from tests.similar.helpers import World

SONGS_TITLE = "## One song, with its album hidden"


@pytest.fixture
def made(tmp_path: Path) -> World:
    db = Database(tmp_path / "given" / "copy.db")
    migrate(db)
    return World(db)


def two_albums(world: World, artists: int = 12, **columns: object) -> list[list[int]]:
    """Artists with three songs on each of two albums, and a genre for every three artists."""
    found = []
    for artist in range(artists):
        found.append(
            [
                world.track(
                    artist=f"Zebra {artist}",
                    album=f"Quartz {artist} {album}",
                    title=f"Walrus {artist} {album} {song}",
                    genre=f"Yodel {artist // 3}",
                    **columns,
                )
                for album in range(2)
                for song in range(3)
            ]
        )
    return found


def run(world: World, capsys: pytest.CaptureFixture[str]) -> tuple[str, str]:
    assert measure_similar.main([str(world.db.path)]) == 0
    out, err = capsys.readouterr()
    return out, err


def row(report: str, name: str, table: int = 0) -> list[float | None]:
    """The cells of the `table`th row called `name`, None for one without a number."""
    lines = [line for line in report.splitlines() if re.match(rf"{re.escape(name)}  ", line)]
    cells = re.findall(r"([0-9.]+)%|too few", lines[table][28:])
    return [float(cell) if cell else None for cell in cells]


def files(folder: Path) -> dict[str, bytes]:
    return {path.name: path.read_bytes() for path in folder.iterdir()}


def test_the_given_file_is_only_read(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    two_albums(made)
    before = files(made.db.path.parent)
    assert list(before) == ["copy.db"]
    run(made, capsys)
    assert files(made.db.path.parent) == before


def test_what_is_only_in_the_wal_is_measured_and_stays(
    made: World, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    folder = tmp_path / "live"
    folder.mkdir()
    with closing(made.db.connect()) as open_elsewhere:  # keeps the -wal from being folded in
        open_elsewhere.execute("PRAGMA wal_autocheckpoint = 0")
        two_albums(made)
        for name in ("copy.db", "copy.db-wal"):
            shutil.copyfile(made.db.path.with_name(name), folder / name)
    before = files(folder)
    assert len(before["copy.db-wal"]) > 0
    assert measure_similar.main([str(folder / "copy.db")]) == 0
    assert row(capsys.readouterr().out, "same artist")[0] == 30.0
    assert files(folder) == before


def test_a_copy_from_an_older_release(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    """0.2.0 has no moodbar features and no house_settings."""
    older = tmp_path / "migrations"
    older.mkdir()
    for file in MIGRATIONS.glob("*.sql"):
        if file.name < "0013":
            shutil.copyfile(file, older / file.name)
    db = Database(tmp_path / "given" / "copy.db")
    migrate(db, older)
    world = World(db)
    tracks = [track for songs in two_albums(world) for track in songs]
    noise = np.random.default_rng(1)
    with db.write() as conn:
        conn.executemany(
            "INSERT INTO moodbars (track_id, content_key, data)"
            " SELECT id, content_key, ? FROM tracks WHERE id = ?",
            [(noise.integers(0, 256, 300, dtype=np.uint8).tobytes(), track) for track in tracks],
        )
    before = files(db.path.parent)
    out, _ = run(world, capsys)
    assert row(out, "moodbar")  # its features were worked out, in the copy
    assert files(db.path.parent) == before


def test_each_signal_all_and_chance(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    two_albums(made)
    out, err = run(made, capsys)
    assert SONGS_TITLE in out
    # 3 songs on the other album are all there is, so 3 of the best 10 at most.
    assert row(out, "same artist")[0] == 30.0
    assert row(out, "all")[0] == 30.0
    # Of the 69 songs that are not on its album, 3 are by the artist, and 15 of the genre.
    assert row(out, "chance") == [4.3, None, 21.7]
    assert row(out, "genre")[2] == 100.0
    assert 3.0 < row(out, "genre")[0] < 30.0
    assert row(out, "all without same artist")[0] < 30.0
    assert "Songs with their album hidden" in err
    assert "Songs with their album hidden" not in out


def test_a_signal_without_data_is_left_out(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    two_albums(made)
    out, _ = run(made, capsys)
    for name in ("similar artists", "years", "playlists", "same sitting", "moodbar"):
        assert f"it is left out: {name}." in out
        assert not re.search(rf"^{name}  ", out, re.MULTILINE)
        assert f"all without {name}" not in out


def test_the_songs_album_is_hidden(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    """With one album to each artist, nothing by the artist is left to find."""
    for artist in range(30):
        for song in range(3):
            made.track(artist=f"Zebra {artist}", album=f"Quartz {artist}", title=f"Walrus {song}")
    out, _ = run(made, capsys)
    assert "Too few songs by an artist with a second album" in out
    assert SONGS_TITLE not in out


def test_a_writer_other_than_the_artist(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    """A second column that no signal reads: here the writers go with the genres."""
    with_writers = two_albums(made, composer="")
    with made.db.write() as conn:
        for artist, songs in enumerate(with_writers):
            conn.executemany(
                "UPDATE tracks SET composer = ? WHERE id = ?",
                [(f"Xylophone {artist // 3}; Nobody {artist}", song) for song in songs],
            )
    out, _ = run(made, capsys)
    assert row(out, "genre")[1] == 100.0
    assert row(out, "chance")[1] == 21.7
    assert "100% have a writer to judge by" in out


def test_a_composer_who_is_the_artist_is_no_writer(
    made: World, capsys: pytest.CaptureFixture[str]
) -> None:
    """It would say again what 'same artist' says."""
    for artist, songs in enumerate(two_albums(made)):
        with made.db.write() as conn:
            conn.executemany(
                "UPDATE tracks SET composer = ? WHERE id = ?",
                [(f"Zebra {artist}; Nobody", song) for song in songs],
            )
    out, _ = run(made, capsys)
    assert "0% have a writer to judge by" in out


def test_similar_artists_from_the_cache(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    two_albums(made)
    with made.db.write() as conn:
        for name, query in queries(conn, [f"zebra {n}" for n in range(12)]).items():
            number = int(name.split()[1])
            near = [(f"Zebra {other}", 1.0) for other in range(12) if other // 3 == number // 3]
            payload = {"type": "SimilarPayload", "version": 1, "fields": {"artists": near}}
            if number < 9:
                conn.execute(
                    "INSERT INTO provider_cache VALUES (?, ?, 1, ?, NULL)",
                    (PROVIDER.name, PROVIDER.cache_key(query), json.dumps(payload)),
                )
    # The switch is off: the copy's cache is measured all the same.
    out, _ = run(made, capsys)
    assert row(out, "similar artists")[2] > 50.0
    assert "cached for the artists of 75% of them" in out
    assert "### Only the songs whose artist has similar artists cached" in out
    assert row(out, "similar artists", table=1)[2] == 100.0  # 2 artists of its genre


def saved_playlists(world: World, count: int) -> None:
    """Playlists whose songs share a genre and nothing else."""
    world.tracks(300, genre="Vanilla")
    for number in range(count):
        world.playlist(world.tracks(10, genre=f"Yodel {number}", title="Walrus"))


def test_hidden_playlist_songs(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    saved_playlists(made, 6)
    out, err = run(made, capsys)
    assert "## Saved playlists" in out
    assert row(out, "genre") == [100.0]
    assert row(out, "all") == [100.0]
    # The 2 hidden songs are in no playlist that the signal can see.
    assert "it is left out: playlists." not in out.split("## Saved playlists")[0]
    assert row(out, "chance")[0] < 30.0
    assert "Saved playlists with a fifth hidden" in err


def test_the_playlist_signal_does_not_see_the_hidden_songs(made: World) -> None:
    saved_playlists(made, 6)
    with made.db.read() as conn:
        library = load_library(conn)
        listener = load_listener(conn, library, made.profile)
    for trial in measure_similar.trials(library, [listener]):
        assert len(trial.hidden) == 2
        assert np.isin(trial.hidden, trial.candidates).all()
        assert not np.isin(trial.seeds, trial.candidates).any()
        assert not any(np.isin(trial.hidden, items).any() for items in trial.listener.playlists)


def test_too_few_playlists(made: World, capsys: pytest.CaptureFixture[str]) -> None:
    saved_playlists(made, 4)
    out, _ = run(made, capsys)
    assert "fewer than 5 saved playlists of 5 songs or more" in out


def test_all_is_what_the_server_adds_up(made: World) -> None:
    tracks = [track for songs in two_albums(made) for track in songs]
    made.playlist(tracks[:20])
    with made.db.read() as conn:
        library = load_library(conn)
        listener = load_listener(conn, library, made.profile)
    matches = Matches(library, listener, np.arange(5), {})
    songs = np.arange(len(library.ids))
    total = dict(
        measure_similar.rows(
            measure_similar.signals(matches, songs), [True] * len(measure_similar.SIGNALS)
        )
    )["all"]
    np.testing.assert_allclose(total, matches.total(songs))
    best, _ = matches.best(songs, np.random.default_rng(1))
    np.testing.assert_allclose(np.sort(total, axis=1)[:, -3:].mean(axis=1), best, rtol=1e-6)


def words(world: World) -> Iterable[str]:
    with world.db.read() as conn:
        for found in conn.execute("SELECT title, artist, album, genre, composer FROM tracks"):
            yield from " ".join(found).split()
        for found in conn.execute("SELECT name FROM profiles UNION SELECT name FROM playlists"):
            yield from found["name"].split()


def test_the_report_holds_no_name_and_no_size(
    made: World, capsys: pytest.CaptureFixture[str]
) -> None:
    tracks = two_albums(made, 37, composer="Xylophone")
    made.playlist([songs[0] for songs in tracks])
    out, err = run(made, capsys)
    for word in set(words(made)):
        if not word.isdigit():
            assert not re.search(rf"\b{re.escape(word)}\b", out + err, re.IGNORECASE), word
    # Every number is a share or a constant of the script.
    left = re.sub(r"[0-9.]+%", "", out + err)
    assert set(re.findall(r"[0-9]+", left)) <= {"5", "50"}


def test_a_database_with_nothing_in_it(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    migrate(Database(tmp_path / "copy.db"))
    assert measure_similar.main([str(tmp_path / "copy.db")]) == 0
    assert "Too few songs" in capsys.readouterr().out


@pytest.mark.parametrize("content", [None, b"not a database at all", b""])
def test_what_is_no_database(
    content: bytes | None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "other.db"
    if content is not None:
        path.write_bytes(content)
    assert measure_similar.main([str(path)]) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "Cannot measure" in err and str(tmp_path) not in err
    assert files(tmp_path) == ({} if content is None else {"other.db": content})
