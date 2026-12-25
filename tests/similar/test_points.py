"""What gives a song points against the starting songs."""

import math

import numpy as np
import pytest

from fig.similar.score import Reason, rarity
from tests.similar.helpers import World

NOTHING = 0.4 + 0.25  # an unknown year, and an unknown moodbar


def approx(*values: float) -> object:
    return pytest.approx(list(values), abs=1e-3)


def test_nothing_known(world: World) -> None:
    start, other = world.tracks(2, artist="")
    assert world.points([start], other) == approx(NOTHING)


def test_similar_artist(world: World) -> None:
    start = world.track(artist="Bänd One")
    near, far, other = (world.track(artist=name) for name in ("NEAR", "Far", "Other"))
    related = {"band one": {"near": 1.0, "far": 0.5, "not here": 0.9}, "other": {"far": 1.0}}
    assert world.points([start], near, far, other, related=related) == approx(
        NOTHING + 4, NOTHING + 2, NOTHING
    )


def test_an_artist_is_not_similar_to_itself(world: World) -> None:
    start, other = world.tracks(2, artist="Band one")
    related = {"band one": {"band one": 1.0}, "": {"band one": 1.0}}
    assert world.points([start], other, related=related) == approx(NOTHING + 3)


def test_same_artist(world: World) -> None:
    start = world.track(artist="Bänd one")
    same, other = world.track(artist="BAND ONE"), world.track(artist="Band two")
    assert world.points([start], same, other) == approx(NOTHING + 3, NOTHING)


def test_genre_by_rarity(world: World) -> None:
    start = world.track(genre="Pop", genres="Pop; Früh Folk; Rock")
    rare = world.track(genre="Rock", genres="Rock; fruh folk")
    common = world.track(genre="rock")
    world.track(genre="Rock")
    other = world.track(genre="Jazz")
    one_tag = world.track(genre="Jazz;Früh folk")
    # 6 songs: Rock is on 4, Folk on 3, and Pop and nothing else on 1.
    assert world.points([start], rare, common, other, one_tag) == approx(
        NOTHING + 2 * math.log(6 / 3) / math.log(6),
        NOTHING + 2 * math.log(6 / 4) / math.log(6),
        NOTHING,
        NOTHING + 2 * math.log(6 / 3) / math.log(6),
    )
    world.playlist([start, rare])
    [picked] = world.pick([start])
    assert picked.reasons == (Reason("playlist"), Reason("genre", "Früh Folk"))


def test_a_genre_on_every_song_says_nothing(world: World) -> None:
    start, other = world.tracks(2, genre="Rock")
    assert world.points([start], other) == approx(NOTHING)


def test_rarity_of_small_libraries() -> None:
    assert rarity(np.array([1, 0]), 0).tolist() == [0, 0]
    assert rarity(np.array([1]), 1).tolist() == [0]
    assert rarity(np.array([1, 10, 100]), 100).tolist() == approx(1, 0.5, 0)


def test_missing_songs_do_not_make_a_genre_common(world: World) -> None:
    start, other = world.tracks(2, genre="Folk")
    world.tracks(2)
    before = world.points([start], other)
    world.tracks(5, genre="Folk", missing_since=5)
    assert world.points([start], other) == before


def test_years(world: World) -> None:
    start = world.track(year=2015, original_year=1980)
    same, near, unknown, wrong = (world.track(year=year) for year in (1980, 1990, None, 0))
    assert world.points([start], same, near, unknown, wrong) == approx(
        1.25, 0.25 + math.exp(-1), NOTHING, NOTHING
    )
    assert world.points([unknown], same, wrong) == approx(NOTHING, NOTHING)


def test_playlist(world: World) -> None:
    start, other, together, twice, apart = world.tracks(5)
    world.playlist([start, together, twice, start])
    world.playlist([twice, start])
    world.playlist([other, apart])
    assert world.points([start], together, twice, apart) == approx(
        NOTHING + 2, NOTHING + 2, NOTHING
    )


def test_sitting(world: World) -> None:
    start, twice, once, late, skipped, repeated = world.tracks(6)
    for day in (0, 1_000_000):
        world.play(start, day + 10_000)
        world.play(twice, day + 10_000 + 1800 * (-1 if day else 1))
        world.play(late, day + 10_000 + 1801)
        world.play(skipped, day + 10_000, kind="skip")
    world.play(once, 10_100)
    world.play(once, 500_000)
    # The starting song twice near one play of the other is still one time.
    world.play(start, 2_000_000)
    world.play(repeated, 2_000_010)
    world.play(start, 2_000_020)
    assert world.points([start], twice, once, late, skipped, repeated) == approx(
        NOTHING + 2, NOTHING, NOTHING, NOTHING, NOTHING
    )


def test_moodbar(world: World) -> None:
    start, same, far, empty, none, old = world.tracks(6)
    world.sound(start, 0.1, 7.0)
    world.sound(same, 0.1, 7.0)
    world.sound(far, 0.3, 7.0)
    world.sound(empty)
    world.sound(old, 0.1, 7.0, key="of another file")
    # Only the first value varies. 0.1, 0.1, and 0.3 have a standard deviation of 0.0943.
    distance = 0.2 / np.std([0.1, 0.1, 0.3])
    assert world.points([start], same, far, empty, none, old) == approx(
        0.9, 0.4 + 0.5 * math.exp(-distance / 4), NOTHING, NOTHING, NOTHING
    )
    assert world.points([empty], same) == approx(NOTHING)


def test_the_three_best_matches_count(world: World) -> None:
    same = world.tracks(2, artist="Band one")
    others = world.tracks(10)
    song = world.track(artist="Band one")
    assert world.points(same[:1], song) == approx(NOTHING + 3)
    assert world.points([*same, *others[:1]], song) == approx(NOTHING + 2)
    assert world.points([*same, *others], song) == approx(NOTHING + 2)


def test_many_songs_are_compared_in_parts(world: World) -> None:
    """The points of a song do not depend on the part it is in."""
    start = world.track(artist="Band one", genre="Folk", year=1980)
    # The starting song is the first, so songs[254] ends a part of 256.
    songs = [*world.tracks(254), *world.tracks(2, artist="Band one"), *world.tracks(343)]
    songs += world.tracks(1, artist="Band one")
    played = songs[254:256]
    for at in (10_000, 1_000_000):
        for song in (start, *played):
            world.play(song, at)
    points = world.points([start], *songs)
    expected = [NOTHING] * 600
    expected[254] = expected[255] = NOTHING + 5
    expected[599] = NOTHING + 3
    assert points == approx(*expected)


def test_reasons(world: World) -> None:
    start = world.track(artist="Bänd One", genre="Folk", year=1980)
    other = world.track(artist="Band two", genre="Folk", year=1981)
    world.tracks(3, genre="Rock", year=1960)
    all_of_it = world.track(artist="band one", genre="folk", year=1980)
    world.playlist([start, other])
    found = {one.track_id: one.reasons for one in world.pick([start])}
    assert found[all_of_it] == (Reason("sameArtist", "Bänd One"), Reason("years"))
    assert found[other] == (Reason("playlist"), Reason("years"))
    related = {"band one": {"band two": 0.9}}
    found = {one.track_id: one.reasons for one in world.pick([start], related=related)}
    assert found[other] == (Reason("similarArtist", "Bänd One"), Reason("playlist"))
    for at in (10_000, 1_000_000):
        world.play(start, at)
        world.play(all_of_it, at)
    found = {one.track_id: one.reasons for one in world.pick([start])}
    assert found[all_of_it] == (Reason("sameArtist", "Bänd One"), Reason("sitting"))


def test_a_reason_names_the_starting_song_that_gave_it(world: World) -> None:
    starts = [world.track(artist=f"Start {n}", genre=f"Genre {n}") for n in range(5)]
    song = world.track(artist="Other", genre="Genre 3")
    related = {"start 1": {"other": 0.3}, "start 4": {"other": 0.8}}
    [picked] = world.pick(starts, related=related, count=1)
    assert picked.track_id == song
    assert picked.reasons == (Reason("similarArtist", "Start 4"), Reason("genre", "Genre 3"))


def test_far_and_unknown_years_are_no_reason(world: World) -> None:
    start = world.track(artist="Band one", year=1980)
    songs = [world.track(artist="Band one", year=year) for year in (1990, None)]
    found = {one.track_id: one.reasons for one in world.pick([start])}
    assert found == {song: (Reason("sameArtist", "Band one"),) for song in songs}
