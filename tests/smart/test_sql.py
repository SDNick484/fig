"""Which tracks rules find, and in what order."""

import pytest

from tests.factories import make_profile
from tests.smart.helpers import NOW, Library, at, rules


@pytest.mark.parametrize(
    ("op", "value", "expected"),
    [
        ("contains", "ETE", ["Été indien", "Un été"]),
        ("notContains", "été", ["Winter", "100% Pure_1"]),
        ("startsWith", "ete", ["Été indien"]),
        ("endsWith", "été", ["Un été"]),
        ("equals", "un ete", ["Un été"]),
        ("notEquals", "UN ÉTÉ", ["Été indien", "Winter", "100% Pure_1"]),
        ("contains", "%", ["100% Pure_1"]),
        ("contains", "e_1", ["100% Pure_1"]),
        ("endsWith", "a much longer text than any of the titles", []),
        ("equals", "' OR 1=1 --", []),
    ],
)
def test_text(lib: Library, op: str, value: str, expected: list[str]) -> None:
    titles = ["Été indien", "Un été", "Winter", "100% Pure_1"]
    ids = {lib.track(title=title): title for title in titles}
    found = lib.find(rules(("title", op, value)))
    assert sorted(ids[i] for i in found) == sorted(expected)


def test_empty_and_not_empty(lib: Library) -> None:
    bare, full = lib.track(), lib.track(genre="Jazz")
    assert lib.find(rules(("genre", "empty"))) == [bare]
    assert lib.find(rules(("genre", "notEmpty"))) == [full]


@pytest.mark.parametrize(
    ("field", "column"),
    [
        ("title", "title"),
        ("artist", "artist"),
        ("albumArtist", "album_artist"),
        ("album", "album"),
        ("genre", "genre"),
        ("composer", "composer"),
        ("comment", "comment"),
    ],
)
def test_each_text_field(lib: Library, field: str, column: str) -> None:
    lib.track()
    wanted = lib.track(**{column: "Needle"})
    assert lib.find(rules((field, "equals", "needle"))) == [wanted]


def test_album_artist_is_the_effective_one_and_filename_has_no_folder(lib: Library) -> None:
    track = lib.track(artist="Sam", path="needle/song.flac")
    assert lib.find(rules(("albumArtist", "equals", "sam"))) == [track]
    assert lib.find(rules(("filename", "equals", "song.flac"))) == [track]
    assert lib.find(rules(("filename", "contains", "needle"))) == []


@pytest.mark.parametrize(
    ("field", "column", "stored", "value"),
    [
        ("year", "year", 1990, 1990),
        ("trackNo", "track_no", 3, 3),
        ("discNo", "disc_no", 2, 2),
        ("length", "length_ms", 61_999, 61),
        ("bitrate", "bitrate", 320, 320),
    ],
)
def test_numbers_and_unknown_ones(
    lib: Library, field: str, column: str, stored: int, value: int
) -> None:
    unknown, known = lib.track(), lib.track(**{column: stored})
    assert lib.find(rules((field, "equals", value))) == [known]
    assert lib.find(rules((field, "notEquals", value))) == [unknown]
    assert lib.find(rules((field, "greater", value - 1))) == [known]
    assert lib.find(rules((field, "less", value + 1))) == [known]
    assert lib.find(rules((field, "greater", value))) == []
    assert lib.find(rules((field, "less", value))) == []


def test_year_is_the_original_one(lib: Library) -> None:
    remaster = lib.track(year=2011, original_year=1975)
    assert lib.find(rules(("year", "equals", 1975))) == [remaster]
    assert lib.find(rules(("year", "equals", 2011))) == []


@pytest.mark.parametrize("field", ["playCount", "skipCount"])
def test_no_stats_row_counts_zero(lib: Library, field: str) -> None:
    new, used = lib.track(), lib.track()
    lib.stats(used, play_count=2, skip_count=2)
    assert lib.find(rules((field, "equals", 0))) == [new]
    assert lib.find(rules((field, "less", 1))) == [new]
    assert lib.find(rules((field, "notEquals", 2))) == [new]
    assert lib.find(rules((field, "greater", 0))) == [used]


def test_score_is_compared_as_shown(lib: Library) -> None:
    unscored, scored = lib.track(), lib.track()
    lib.stats(scored, score=74.6)
    assert lib.find(rules(("score", "equals", 75))) == [scored]
    assert lib.find(rules(("score", "notEquals", 75))) == [unscored]
    assert lib.find(rules(("score", "less", 101))) == [scored]


def test_no_stars_is_both_unrated_and_zero(lib: Library) -> None:
    unrated, zero, four = lib.track(), lib.track(), lib.track()
    lib.stats(zero, rating=0)
    lib.stats(four, rating=8)
    assert lib.find(rules(("rating", "equals", 0))) == [unrated, zero]
    assert lib.find(rules(("rating", "notEquals", 0))) == [four]
    assert lib.find(rules(("rating", "notEquals", 8))) == [unrated, zero]
    assert lib.find(rules(("rating", "less", 9))) == [zero, four]


def test_statistics_are_one_profiles_own(lib: Library) -> None:
    track = lib.track()
    with lib.db.write() as conn:
        other = make_profile(conn, "Sam")
    lib.stats(track, profile=other, play_count=5, rating=10, last_played=NOW)
    assert lib.find(rules(("playCount", "equals", 0))) == [track]
    assert lib.find(rules(("lastPlayed", "inLast", 1, "days"))) == []


@pytest.mark.parametrize(
    ("amount", "unit", "edge"),
    [
        (2, "hours", at(2026, 3, 31, 10)),
        (2, "days", at(2026, 3, 29)),
        (2, "weeks", at(2026, 3, 17)),
        # Calendar steps: the day is held to the end of a shorter month.
        (1, "months", at(2026, 2, 28)),
        (13, "months", at(2025, 2, 28)),
        (2, "years", at(2024, 3, 31)),
    ],
)
def test_in_the_last(lib: Library, amount: int, unit: str, edge: int) -> None:
    before, on = lib.track(added_at=edge - 1), lib.track(added_at=edge)
    assert lib.find(rules(("addedAt", "inLast", amount, unit))) == [on]
    assert lib.find(rules(("addedAt", "notInLast", amount, unit))) == [before]


@pytest.mark.parametrize("unit", ["hours", "days", "weeks", "months", "years"])
def test_a_span_longer_than_the_calendar(lib: Library, unit: str) -> None:
    track = lib.track(added_at=0)
    assert lib.find(rules(("addedAt", "inLast", 10**12, unit))) == [track]
    assert lib.find(rules(("addedAt", "notInLast", 10**12, unit))) == []


@pytest.mark.parametrize("field", ["firstPlayed", "lastPlayed"])
def test_never_played_is_not_played_lately(lib: Library, field: str) -> None:
    column = {"firstPlayed": "first_played", "lastPlayed": "last_played"}[field]
    never, long_ago, lately = lib.track(), lib.track(), lib.track()
    lib.stats(long_ago, **{column: at(2020, 1, 1)})
    lib.stats(lately, **{column: at(2026, 3, 1)})
    assert lib.find(rules((field, "notInLast", 6, "months"))) == [never, long_ago]
    assert lib.find(rules((field, "inLast", 6, "months"))) == [lately]
    assert lib.find(rules((field, "between", 0, NOW))) == [long_ago, lately]


def test_between_includes_both_ends(lib: Library) -> None:
    low, high = lib.track(added_at=100), lib.track(added_at=200)
    lib.track(added_at=99)
    lib.track(added_at=201)
    assert lib.find(rules(("addedAt", "between", 100, 200))) == [low, high]


def test_all_any_and_everything(lib: Library) -> None:
    a = lib.track(artist="Alex", year=1990)
    b = lib.track(artist="Alex", year=2000)
    c = lib.track(artist="Sam", year=1990)
    terms = (("artist", "equals", "alex"), ("year", "equals", 1990))
    assert lib.find(rules(*terms)) == [a]
    assert lib.find(rules(*terms, match="any")) == [a, b, c]
    assert lib.find(rules(match="everything")) == [a, b, c]


def test_missing_files_are_left_out(lib: Library) -> None:
    there = lib.track()
    lib.track(missing_since=5)
    assert lib.find(rules(match="everything")) == [there]
    assert lib.find(rules(("title", "notEmpty"), match="any")) == [there]


def test_fifty_terms(lib: Library) -> None:
    track = lib.track()
    many = [("playCount", "equals", 0)] * 50
    assert lib.find(rules(*many)) == [track]
    assert lib.find(rules(*many, match="any")) == [track]


def by(field: str, descending: bool = False, limit: int | None = None) -> dict[str, object]:
    sort = {"field": field, "descending": descending}
    return rules(match="everything", sort=sort, limit=limit)


@pytest.mark.parametrize(
    ("field", "column"),
    [("rating", "rating"), ("score", "score"), ("lastPlayed", "last_played")],
)
def test_unknown_sorts_last_both_ways(lib: Library, field: str, column: str) -> None:
    none, low, high = lib.track(), lib.track(), lib.track()
    lib.stats(low, **{column: 1})
    lib.stats(high, **{column: 9})
    assert lib.find(by(field)) == [low, high, none]
    assert lib.find(by(field, descending=True)) == [high, low, none]


def test_text_sorts_ignoring_case_and_accents_with_empty_last(lib: Library) -> None:
    none, b = lib.track(), lib.track(album="banana")
    a, e = lib.track(album="Apple"), lib.track(album="Éclair")
    assert lib.find(by("album")) == [a, b, e, none]
    assert lib.find(by("album", descending=True)) == [e, b, a, none]


def test_ties_go_by_id_and_the_limit_follows_the_sort(lib: Library) -> None:
    ids = [lib.track(year=year) for year in (2000, 1990, 2000, 1990)]
    assert lib.find(by("year")) == [ids[1], ids[3], ids[0], ids[2]]
    assert lib.find(by("year", descending=True)) == [ids[0], ids[2], ids[1], ids[3]]
    assert lib.find(by("year", descending=True, limit=3)) == [ids[0], ids[2], ids[1]]


@pytest.mark.parametrize(
    "field",
    ["title", "artist", "albumArtist", "album", "genre", "composer", "comment", "filename",
     "year", "trackNo", "discNo", "length", "bitrate", "playCount", "skipCount", "score",
     "rating", "addedAt", "firstPlayed", "lastPlayed"],
)  # fmt: skip
def test_every_field_sorts(lib: Library, field: str) -> None:
    track = lib.track()
    assert lib.find(by(field)) == [track]


def test_random(lib: Library) -> None:
    ids = [lib.track() for _ in range(30)]
    shuffled = rules(match="everything", sort="random")
    first = lib.find(shuffled, seed=1)
    assert sorted(first) == ids
    assert first != ids
    assert lib.find(shuffled, seed=1) == first
    assert lib.find(shuffled, seed=2) != first
    assert len({tuple(lib.find(shuffled)) for _ in range(3)}) > 1
    limited = lib.find(rules(match="everything", sort="random", limit=5), seed=1)
    assert len(set(limited)) == 5
