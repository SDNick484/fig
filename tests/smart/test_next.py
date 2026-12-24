"""The next songs of a smart playlist that is played endlessly."""

import pytest

from fig.smart.rules import parse_rules
from fig.smart.sql import next_ids
from tests.factories import make_track
from tests.smart.helpers import NOW, Library, rules

EVERYTHING = rules(match="everything")
RANDOM = {**EVERYTHING, "sort": "random"}


def pick(
    lib: Library,
    raw: dict[str, object] = EVERYTHING,
    *,
    count: int = 15,
    upcoming: list[int] | None = None,
    recent: list[int] | None = None,
    seed: int | None = None,
) -> list[int]:
    with lib.db.read() as conn:
        return next_ids(
            conn,
            parse_rules(raw),
            lib.profile,
            count=count,
            upcoming=upcoming or [],
            recent=recent or [],
            now=NOW,
            seed=seed,
        )


def songs(lib: Library, how_many: int) -> list[int]:
    with lib.db.write() as conn:
        return [make_track(conn, title=f"Song {n:02}") for n in range(how_many)]


@pytest.mark.parametrize("descending", [False, True])
def test_sorted_rules_continue_in_order(lib: Library, descending: bool) -> None:
    ids = songs(lib, 40)
    if descending:
        ids.reverse()
    raw = rules(match="everything", sort={"field": "title", "descending": descending})
    first = pick(lib, raw)
    assert first == ids[:15]
    assert pick(lib, raw, recent=first) == ids[15:30]


def test_random_rules_give_a_new_order_each_time(lib: Library) -> None:
    ids = songs(lib, 40)
    assert pick(lib, RANDOM, seed=1) == pick(lib, RANDOM, seed=1)
    assert pick(lib, RANDOM, seed=1) != pick(lib, RANDOM, seed=2)
    one, two = pick(lib, RANDOM), pick(lib, RANDOM)
    assert one != two  # one chance in about 10 ** 22 of being the same
    assert len(set(one)) == 15
    assert set(one) <= set(ids)


def test_a_random_pick_leaves_out_both_lists(lib: Library) -> None:
    ids = songs(lib, 20)
    found = pick(lib, RANDOM, count=10, upcoming=ids[:5], recent=ids[5:10])
    assert sorted(found) == ids[10:]


@pytest.mark.parametrize("raw", [EVERYTHING, RANDOM])
def test_the_songs_on_screen_are_never_picked(lib: Library, raw: dict[str, object]) -> None:
    a, b, c = songs(lib, 3)
    assert pick(lib, raw, upcoming=[a, b, c]) == []
    assert pick(lib, raw, upcoming=[a, b, c], recent=[a, b, c]) == []
    assert pick(lib, raw, upcoming=[a, b]) == [c]


@pytest.mark.parametrize("raw", [EVERYTHING, RANDOM])
def test_songs_added_longest_ago_come_back_first(lib: Library, raw: dict[str, object]) -> None:
    a, b, c = songs(lib, 3)
    assert pick(lib, raw, recent=[c, a, b]) == [c, a, b]
    assert pick(lib, raw, recent=[c, a, b], count=1) == [c]
    assert pick(lib, raw, recent=[c, a, b], upcoming=[c]) == [a, b]


def test_a_song_added_again_counts_from_its_last_time(lib: Library) -> None:
    a, b, c = songs(lib, 3)
    assert pick(lib, recent=[a, b, c, a]) == [b, c, a]


def test_new_matches_come_before_old_ones(lib: Library) -> None:
    a, b, c = songs(lib, 3)
    assert pick(lib, recent=[c, a]) == [b, c, a]


def test_only_matches_come_back(lib: Library) -> None:
    jazz = lib.track(genre="Jazz")
    rock = lib.track(genre="Rock")
    raw = rules(("genre", "equals", "jazz"))
    assert pick(lib, raw, recent=[rock, jazz]) == [jazz]


def test_the_limit_in_the_rules_does_not_limit_picks(lib: Library) -> None:
    ids = songs(lib, 12)
    assert pick(lib, rules(match="everything", limit=5)) == ids


@pytest.mark.parametrize("raw", [EVERYTHING, RANDOM])
def test_missing_tracks_are_never_picked(lib: Library, raw: dict[str, object]) -> None:
    here = lib.track()
    gone = lib.track(missing_since=NOW)
    assert pick(lib, raw) == [here]
    assert pick(lib, raw, recent=[gone, here]) == [here]


def test_unknown_ids_are_ignored(lib: Library) -> None:
    a, b = songs(lib, 2)
    assert pick(lib, upcoming=[0, -1, 10**30], recent=[999_999, a]) == [b, a]
