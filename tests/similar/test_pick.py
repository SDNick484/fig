"""Which songs are picked, and in which order."""

import random
from collections import Counter
from itertools import pairwise

import pytest

from fig.similar.load import load_library, load_listener
from fig.similar.score import Wanted, pick
from tests.factories import make_profile, make_track
from tests.similar.helpers import DAY, NOW, World


def fitting(world: World, count: int, **columns: object) -> list[int]:
    """Songs by an artist each that go with a starting song of Folk from 1980."""
    return world.tracks(count, **{"genre": "Folk", "year": 1980, **columns})


@pytest.fixture
def start(world: World) -> int:
    """A song of Folk from 1980, in a library where Folk is rare enough to count."""
    world.tracks(800, artist="Someone else", genre="Rock", year=1900)
    return world.track(artist="Start", genre="Folk", year=1980)


def test_only_songs_that_fit(world: World, start: int) -> None:
    songs = fitting(world, 3)
    assert sorted(world.ids([start])) == songs
    assert world.ids([world.track(artist="Alone")]) == []


def test_each_song_once(world: World, start: int) -> None:
    fitting(world, 30)
    ids = world.ids([start], count=50)
    assert len(ids) == len(set(ids)) == 30


def test_never_picked(world: World, start: int) -> None:
    good, playing, one_star, three_halves, gone, second = fitting(world, 6)
    world.stats(one_star, rating=2)
    world.stats(three_halves, rating=3)
    world.playlist([start, one_star, three_halves])  # so that their points are enough
    with world.db.write() as conn:
        conn.execute("UPDATE tracks SET missing_since = 5 WHERE id = ?", (gone,))
    ids = world.ids([start, second], upcoming=[playing])
    assert sorted(ids) == sorted([good, three_halves])


@pytest.mark.parametrize("why", ["seed", "upcoming", "disliked", "missing"])
def test_the_same_song_on_another_album(world: World, start: int, why: str) -> None:
    song = fitting(world, 1, artist="Bänd", title="Söng", album="One")[0]
    copy = fitting(world, 1, artist="band", title="SONG", album="Two")[0]
    other = fitting(world, 1, artist="Band", title="Other")[0]
    seeds, upcoming = [start], []
    if why == "seed":
        seeds.append(song)
    elif why == "upcoming":
        upcoming.append(song)
    elif why == "disliked":
        world.stats(song, rating=1)
    else:
        with world.db.write() as conn:
            conn.execute("UPDATE tracks SET missing_since = 5 WHERE id = ?", (song,))
    if why == "upcoming":  # it is by the same artist, and so may not follow at once
        upcoming.append(start)
    assert world.ids(seeds, upcoming=upcoming) == [other]
    assert copy not in world.ids(seeds, upcoming=upcoming, recent=[copy])


def test_two_copies_are_one_pick(world: World, start: int) -> None:
    fitting(world, 2, artist="Band", title="Song")
    assert len(world.ids([start])) == 1


def test_songs_without_an_artist_are_different_songs(world: World, start: int) -> None:
    songs = fitting(world, 4, artist="", title="Intro")
    assert sorted(world.ids([start, songs[0]])) == songs[1:]


def test_two_songs_by_an_artist_in_fifteen(world: World, start: int) -> None:
    artist_of = {}
    for n in range(12):
        for song in fitting(world, 20, artist=f"Band {n}"):
            artist_of[song] = n
    # By three artists, so that the limits hold for them too.
    starts = [start, *(next(s for s, a in artist_of.items() if a == n) for n in (0, 1))]
    upcoming: list[int] = []
    for seed in range(5):
        # One at a time, as an endless list asks, and many at once.
        for count in (1, 1, 1, 30, 1, 1):
            picks = world.ids(starts, count=count, seed=seed, upcoming=upcoming[-40:])
            assert len(picks) == count
            upcoming += picks
    artists = [artist_of[song] for song in upcoming]
    assert all(a != b for a, b in pairwise(artists))
    for first in range(len(artists)):
        assert max(Counter(artists[first : first + 15]).values()) <= 2


def test_fewer_songs_when_the_artists_run_out(world: World, start: int) -> None:
    for artist in ("Band one", "Band two", "Band three"):
        fitting(world, 10, artist=artist)
    starts = [start, *fitting(world, 2)]
    picks = world.pick(starts)
    # Two by each. The last one is left out when only its artist's own song comes before it.
    assert len(picks) in (5, 6)


@pytest.mark.parametrize("artists", [1, 2])
def test_starting_songs_by_few_artists_lift_the_limits(world: World, artists: int) -> None:
    songs = {n: world.tracks(20, artist=f"Band {n}") for n in range(artists)}
    starts = [song for n in songs for song in songs[n][:4]]
    ids = world.ids(starts, count=artists * 16)
    assert sorted(ids) == sorted(song for n in songs for song in songs[n][4:])


def test_the_limits_stay_for_other_artists(world: World) -> None:
    starts = world.tracks(2, artist="Band", genre="Folk", year=1980)
    world.tracks(100, artist="Someone else", genre="Rock", year=1900)
    fitting(world, 10, artist="Another")
    assert len(world.ids(starts)) == 1


def test_recent_songs_come_back_last(world: World, start: int) -> None:
    songs = fitting(world, 6)
    recent = [songs[3], songs[1], songs[4], songs[3]]
    # They have just been played, which does not keep them from coming back.
    for song in recent[:3]:
        world.stats(song, last_played=NOW - 60)
    ids = world.ids([start], recent=recent)
    assert sorted(ids[:3]) == [songs[0], songs[2], songs[5]]
    assert ids[3:] == [songs[1], songs[4], songs[3]]
    assert world.ids([start], recent=recent, upcoming=[songs[1]])[3:] == [songs[4], songs[3]]


def test_recent_songs_that_do_not_fit_stay_away(world: World, start: int) -> None:
    [other] = world.tracks(1, genre="Jazz")
    assert world.ids([start], recent=[other]) == []


def test_a_copy_of_a_recent_song_is_recent(world: World, start: int) -> None:
    fitting(world, 2, artist="Band", title="Song")
    [other] = fitting(world, 1)
    song = other - 1
    assert world.ids([start], recent=[song]) == [other, song]


def test_dice(world: World, start: int) -> None:
    fitting(world, 200)
    assert world.pick([start], seed=5) == world.pick([start], seed=5)
    assert world.ids([start], seed=None) != world.ids([start], seed=None)


def test_drawn_from_the_best(world: World, start: int) -> None:
    """From the best 5 times the count, and the better the more often."""
    ranked = [fitting(world, 1, year=1980 + n)[0] for n in range(20)]
    with world.db.read() as conn:
        library = load_library(conn)
        listener = load_listener(conn, library, world.profile)
    drawn: Counter[int] = Counter()
    for seed in range(1500):
        for one in pick(library, listener, Wanted(1, [start]), related={}, now=NOW, seed=seed):
            drawn[ranked.index(one.track_id)] += 1
    # The chances are 5, 4, 3, 2, and 1 of 15.
    assert set(drawn) == set(range(5))
    for place in range(5):
        assert drawn[place] == pytest.approx(100 * (5 - place), abs=60)


def test_taste(world: World, start: int) -> None:
    """A rating wins over a score, and neither is neutral."""
    songs = loved, scored, _, low = fitting(world, 4, year=None)
    world.playlist([start, *songs])
    world.stats(loved, rating=10, score=0.0, last_played=NOW - 30 * DAY)
    world.stats(scored, score=100.0)
    world.stats(low, score=0.0)
    drawn = Counter(world.ids([start], count=1, seed=seed)[0] for seed in range(300))
    # The chances are 4, 3, 2, and 1 of 10.
    assert [drawn[song] for song in songs] == pytest.approx([120, 90, 60, 30], abs=28)


def test_played_in_the_last_day(world: World, start: int) -> None:
    before, within, skipped = fitting(world, 3)
    world.stats(before, last_played=NOW - DAY - 60)
    world.stats(within, last_played=NOW - DAY + 60)
    world.stats(skipped, last_played=None, skip_count=1)
    assert sorted(world.ids([start])) == [before, skipped]
    # 3 points more for the artist are enough to play it again.
    [same] = fitting(world, 1, artist="Start")
    world.stats(same, last_played=NOW - 60)
    assert same in world.ids([start])


def test_forgotten(world: World) -> None:
    start = world.track()
    world.tracks(3)
    recent, old, never, unloved = world.tracks(4)
    # 0.65 for nothing known, and 0.6 for the rating. It takes 0.5 more to fit.
    for song, played, rating in (
        (recent, NOW - 364 * DAY, 8),
        (old, NOW - 366 * DAY, 8),
        (never, None, 8),
        (unloved, NOW - 366 * DAY, 6),
    ):
        world.stats(song, rating=rating, last_played=played)
    assert sorted(world.ids([start])) == [old, never]


def test_skips_lower_the_artist(world: World) -> None:
    start = world.track(artist="Band one")
    songs = world.tracks(6, artist="Band one")
    other = world.track(artist="Band two")
    world.playlist([start, other])
    assert sorted(world.ids([start])) == [*songs, other]
    # Of 3.65 points, one skip leaves 2.15, and two leave 0.65.
    assert sorted(world.ids([start], skipped=songs[:1] * 3)) == [*songs, other]
    assert world.ids([start], skipped=songs[:2]) == [other]
    # The other one has 2.65.
    assert sorted(world.ids([start], skipped=[other])) == songs


def test_skips_lower_by_three_at_most(world: World) -> None:
    start = world.track(artist="Band one", genre="Folk", year=1980)
    songs = world.tracks(5, artist="Band one", genre="Folk", year=1980)
    world.tracks(100)
    # 3 for the artist, 1 for the year, more than 1 for the genre, and 0.25 is over 4.5.
    assert songs[4] in world.ids([start], skipped=songs[:4])


def test_two_moods(world: World) -> None:
    """The larger one does not take every place, also with more starting songs than places."""
    dice = random.Random(1)
    kinds: dict[str, list[int]] = {}
    with world.db.write() as conn:
        for kind in ("Folk", "Metal"):
            kinds[kind] = [
                make_track(
                    conn,
                    artist=f"{kind} band {dice.randrange(150)}",
                    genre=kind,
                    genres=f"{kind}; {kind} {n % 4}",
                    year=dice.randint(1970, 2000),
                )
                for n in range(1000)
            ]
    metal = set(kinds["Metal"])
    for larger, smaller in ((40, 10), (12, 4), (100, 20), (400, 100)):
        seeds = kinds["Folk"][:larger] + kinds["Metal"][:smaller]
        found = [len(metal & set(world.ids(seeds, seed=seed))) for seed in range(8)]
        assert sum(1 for count in found if 0 < count < 15) >= 6, (larger, smaller, found)
        assert 8 <= sum(found) <= 60, (larger, smaller, found)


def test_a_mood_whose_songs_all_match_less(world: World) -> None:
    """Each starting song has its turn with the songs that go with it best."""
    seeds = fitting(world, 9) + fitting(world, 3, genre="Metal", year=2000)
    fitting(world, 200)
    metal = set(fitting(world, 200, genre="Metal", year=1998))
    world.tracks(800, genre="Rock", year=1900)
    found = [len(metal & set(world.ids(seeds, seed=seed))) for seed in range(20)]
    # A quarter of the starting songs, and so of 300 picks.
    assert sum(found) == pytest.approx(75, abs=30)


def test_an_endless_list_does_not_wander(world: World) -> None:
    dice = random.Random(1)
    kinds: dict[int, str] = {}
    with world.db.write() as conn:
        for kind, years in (("Folk", (1965, 1990)), ("Metal", (1980, 2005))):
            for n in range(1000):
                track = make_track(
                    conn,
                    artist=f"{kind} band {n % 60}",
                    genre=f"{kind} {n % 5}",
                    year=dice.randint(*years),
                )
                kinds[track] = kind
    folk = [track for track, kind in kinds.items() if kind == "Folk"]
    seeds = dice.sample(folk, 10)
    with world.db.read() as conn:
        library = load_library(conn)
        listener = load_listener(conn, library, world.profile)
    upcoming, added = seeds[:1], []
    picked = 0
    for turn in range(200):
        wanted = Wanted(16 - len(upcoming), seeds, upcoming, added[-1000:])
        picks = pick(library, listener, wanted, related={}, now=NOW, seed=turn)
        assert picks
        new = [one.track_id for one in picks]
        added += new
        upcoming = [*upcoming, *new][3:]  # three songs later
        picked += sum(kinds[track] == "Folk" for track in new)
    assert len(added) > 550
    assert picked / len(added) >= 0.95


def test_another_listener_changes_nothing(world: World, start: int) -> None:
    songs = fitting(world, 25)
    before = world.pick([start], seed=3)
    with world.db.write() as conn:
        sam = make_profile(conn, "Sam")
    for n, song in enumerate(songs):
        world.stats(song, profile=sam, rating=n % 11, score=n, last_played=NOW - 60 * n)
        world.play(start, n * 100_000, profile=sam)
        world.play(song, n * 100_000, profile=sam)
        world.play(song, n * 100_000 + 60, profile=sam)
    world.playlist([start, *songs[:12]], profile=sam)
    assert world.pick([start], seed=3) == before
    assert world.pick([start], seed=3, profile=sam) != before


def test_ids(world: World, start: int) -> None:
    fitting(world, 30)
    strange = [0, -5, 999_999, 2**63, 2**70, -(2**70)]
    expected = world.pick([start])
    assert (
        world.pick([start, *strange, start], upcoming=strange, recent=strange, skipped=strange)
        == expected
    )
    assert world.pick(strange) == []
    assert world.pick([]) == []
    with world.db.write() as conn:
        conn.execute("UPDATE tracks SET missing_since = 5 WHERE id = ?", (start,))
    assert len(world.pick([start])) == 15


def test_tiny_libraries(world: World) -> None:
    assert world.ids([1]) == []
    only = world.track(genre="Folk")
    assert world.ids([only]) == []
    one_artist = world.tracks(3, artist="Band")
    assert sorted(world.ids(one_artist[:1])) == one_artist[1:]


def test_unknown_artists_have_no_limit_and_no_skips(world: World) -> None:
    starts = world.tracks(2, artist="", genre="Folk", year=1980)
    world.tracks(100, artist="Someone else", genre="Rock", year=1900)
    songs = fitting(world, 5, artist="")
    assert sorted(world.ids(starts, skipped=starts)) == songs
