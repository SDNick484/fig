"""The library is kept in memory, and is read again when it changed."""

import shutil
from pathlib import Path

import numpy as np
from mutagen.flac import FLAC

from fig.config import Settings
from fig.jobs.worker import JobContext
from fig.library.scanner import scan
from fig.similar.load import SOUND_SECONDS, LibraryCache, load_listener
from fig.similar.score import Library
from tests.factories import make_profile
from tests.similar.helpers import World


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


def get(cache: LibraryCache, world: World) -> Library:
    with world.db.read() as conn:
        return cache.get(conn)


def test_kept_between_calls(world: World) -> None:
    song = world.track()
    cache = LibraryCache()
    library = get(cache, world)
    # What a listener does is not a reason to read it again.
    world.stats(song, rating=8, last_played=5)
    world.play(song, 5)
    world.playlist([song])
    assert get(cache, world) is library


def test_read_again_after_a_scan(world: World, settings: Settings, library: Path) -> None:
    ctx = JobContext(world.db, settings)
    source = next(library.rglob("*.flac"))
    paths = [settings.music_dir / name for name in ("one.flac", "two.flac")]

    def store(path: Path, **tags: str) -> None:
        audio = FLAC(path)
        audio.delete()
        audio.update({name: [value] for name, value in tags.items()})
        audio.save()

    shutil.copyfile(source, paths[0])
    store(paths[0], title="One", artist="Band one", genre="Folk", date="1980")
    scan(ctx)
    cache = LibraryCache()
    before = get(cache, world)
    assert before.artists == ["", "band one"]
    assert before.year.tolist() == [1980]

    # Edited tags, and a new file. The new length makes sure that the change is seen.
    store(paths[0], title="One", artist="Band number two", genre="Rock", date="1990")
    shutil.copyfile(source, paths[1])
    store(paths[1], title="Two", artist="Band three", genre="Rock")
    scan(ctx)
    after = get(cache, world)
    assert sorted(after.artists) == ["", "band number two", "band three"]
    assert after.genre_names == ["Rock"]
    assert sorted(after.year.tolist()) == [0, 1990]

    paths[1].unlink()
    scan(ctx)
    gone = get(cache, world)
    assert sorted(gone.missing.tolist()) == [False, True]
    assert get(cache, world) is gone


def test_moodbars_are_read_again_after_a_while(world: World) -> None:
    one, two = world.tracks(2)
    clock = Clock()
    cache = LibraryCache(clock)
    before = get(cache, world)
    world.sound(one, 1.0)
    world.sound(two, 3.0)
    clock.now = SOUND_SECONDS - 1
    assert get(cache, world) is before
    clock.now = SOUND_SECONDS
    after = get(cache, world)
    assert after.has_sound.tolist() == [True, True]
    assert after.sound[:, 0].tolist() == [-1, 1]
    assert not after.sound[:, 1:].any()  # equal values say nothing
    assert after.artist is before.artist
    assert not before.has_sound.any()


def test_an_empty_library(world: World) -> None:
    library = get(LibraryCache(), world)
    assert len(library.ids) == 0
    assert library.positions([1, 2]).tolist() == []
    with world.db.read() as conn:
        listener = load_listener(conn, library, world.profile)
    assert listener.playlists[0].tolist() == []


def test_a_listener(world: World) -> None:
    one, two, three = world.tracks(3)
    with world.db.write() as conn:
        sam = make_profile(conn, "Sam")
    world.stats(two, rating=7, score=61.5, last_played=9)
    world.stats(three, profile=sam, rating=1)
    world.playlist([three, one, three])
    world.playlist([two])
    world.playlist([one], profile=sam)
    world.play(three, 200)
    world.play(two, 100)
    world.play(one, 150, profile=sam)
    world.play(one, 160, kind="skip")
    library = get(LibraryCache(), world)
    with world.db.read() as conn:
        listener = load_listener(conn, library, world.profile)
    np.testing.assert_equal(listener.rating, [np.nan, 7, np.nan])
    np.testing.assert_equal(listener.score, [np.nan, 61.5, np.nan])
    assert listener.last_played.tolist() == [0, 9, 0]
    assert [sorted(songs.tolist()) for songs in listener.playlists] == [[0, 2, 2], [1]]
    assert (listener.play_song.tolist(), listener.play_at.tolist()) == ([1, 2], [100, 200])


def test_artists_of(world: World) -> None:
    one, two, unknown = (world.track(artist=name) for name in ("Bänd", "Other", ""))
    again = world.track(artist="BAND")
    library = get(LibraryCache(), world)
    assert library.artists_of([two, one, unknown, again, 999]) == ["other", "band"]
