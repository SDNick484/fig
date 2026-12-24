"""The filter bar's grammar, and the SQL it compiles to."""

import random
import sqlite3

import pytest

from fig.collection.filter_parser import And, Node, Nop, Not, Or, Term, parse_filter
from fig.collection.filter_sql import TRACKS_WITH_STATS, compile_filter
from fig.db import Database, migrate
from fig.text import fold
from tests.factories import make_profile, make_track

# The shape of the table that the statistics migration makes.
STATS_TABLE = """
CREATE TABLE IF NOT EXISTS stats (
    profile_id INTEGER NOT NULL, track_id INTEGER NOT NULL,
    play_count INTEGER NOT NULL DEFAULT 0, skip_count INTEGER NOT NULL DEFAULT 0,
    score REAL, rating INTEGER, first_played INTEGER, last_played INTEGER,
    PRIMARY KEY (profile_id, track_id))
"""


def word(value: str, column: str | None = None, op: str = "contains") -> Term:
    return Term(column, op, value)


# Parsing


def test_words_are_anded() -> None:
    assert parse_filter("a b") == And((word("a"), word("b")))
    assert parse_filter("a AND b") == And((word("a"), word("b")))


def test_or() -> None:
    assert parse_filter("a OR b") == Or((word("a"), word("b")))
    assert parse_filter("a b OR c") == Or((And((word("a"), word("b"))), word("c")))
    assert parse_filter("a or b") == And((word("a"), word("or"), word("b")))
    assert parse_filter("ORB") == word("ORB")


def test_parentheses_and_not() -> None:
    assert parse_filter("(a OR b) -c") == And((Or((word("a"), word("b"))), Not(word("c"))))
    assert parse_filter("-(a b)") == Not(And((word("a"), word("b"))))
    assert parse_filter("a) b") == And((word("a"), word("b")))


def test_quotes() -> None:
    assert parse_filter('"two words"') == word("two words")
    assert parse_filter(r'"say \"hi\" \\ \x"') == word('say "hi" \\ \\x')
    assert parse_filter('"re:zero OR -(x)"') == word("re:zero OR -(x)")
    assert parse_filter('artist:"The Band"') == word("The Band", "artist")


def test_columns_and_operators() -> None:
    assert parse_filter("year:>=1990") == Term("year", ">=", 1990)
    assert parse_filter("YEAR: >= 1990") == Term("year", ">=", 1990)
    assert parse_filter("length:<4:00") == Term("length", "<", 240)
    assert parse_filter("length:1:02:03") == Term("length", "=", 3723)
    assert parse_filter("rating:>3") == Term("rating", ">", 6.0)
    assert parse_filter("rating:4.5") == Term("rating", "=", 9)
    assert parse_filter("rating:4.3") == Term("rating", "=", 9)
    assert parse_filter("playcount:!=2") == Term("playcount", "!=", 2)
    assert parse_filter("year:<>2") == Term("year", "!=", 2)
    assert parse_filter("title:x") == word("x", "title")
    assert parse_filter("title:>x") == word("x", "title")
    assert parse_filter("title:==x") == Term("title", "=", "x")
    assert parse_filter("title:!x") == Term("title", "!=", "x")
    assert parse_filter("title:=") == Term("title", "=", "")
    assert parse_filter("title:re:zero") == word("re:zero", "title")


def test_every_column_is_known() -> None:
    text = "title artist album albumartist composer genre comment filename"
    for column in text.split():
        assert parse_filter(f"{column}:x") == word("x", column)
    numbers = "year originalyear track disc length bitrate samplerate playcount skipcount score"
    for column in [*numbers.split(), "rating"]:
        node = parse_filter(f"{column}:1")
        assert isinstance(node, Term)
        assert node.column == column


def test_unknown_columns_and_hyphens_are_text() -> None:
    assert parse_filter("re:zero") == word("re:zero")
    assert parse_filter("12:30") == word("12:30")
    assert parse_filter("performer:x") == word("performer:x")
    assert parse_filter("blink-182") == word("blink-182")


@pytest.mark.parametrize(
    "text",
    [
        "year:abc",
        "year:1.5",
        "year:99999999999",
        "playcount:-1",
        "length:4m",
        "length:1:2:3:4",
        "rating:6",
        "rating:nan",
        "rating:f0.2",
        "score:high",
    ],
)
def test_a_value_of_the_wrong_type_is_searched_for_as_text(text: str) -> None:
    assert parse_filter(text) == word(text.split(":", 1)[1])


@pytest.mark.parametrize(
    "text",
    [
        "",
        "   ",
        "-",
        "(",
        ")",
        "()",
        "year:",
        "year:=",
        "year:>",
        "title:",
        "title:!=",
        "rating:==",
        '"',
        '""',
        "- OR",
        ">",
        "=",
    ],
)
def test_nothing_to_search_for(text: str) -> None:
    assert parse_filter(text) == Nop()


@pytest.mark.parametrize(
    "text",
    ["foo OR", "foo OR OR", "foo -", "foo (", "foo year:", "(foo", "foo -OR"],
)
def test_the_unfinished_part_is_ignored(text: str) -> None:
    node = parse_filter(text)
    assert node in (word("foo"), Or((word("foo"),)))


def test_an_or_with_nothing_before_it_is_a_word() -> None:
    assert parse_filter("OR") == word("OR")
    assert parse_filter("OR foo") == And((word("OR"), word("foo")))


def test_an_open_quote_searches_for_what_is_there() -> None:
    assert parse_filter('"open') == word("open")


def test_deep_nesting_is_plain_text() -> None:
    fine = "(" * 50 + "a" + ")" * 50
    assert parse_filter(fine) == word("a")
    for text in ("(" * 51 + "a", "-" * 51 + "a", "-(" * 26 + "a"):
        assert parse_filter(text) == word(text)


def test_long_text_is_plain_text() -> None:
    assert isinstance(parse_filter("a " * 500), And)
    long = "a " * 501
    assert parse_filter(long) == word(long.strip())


# The fold function


def test_fold_drops_case_and_accents() -> None:
    assert fold("Émile ÆØ Straße") == fold("emile æø strasse")
    assert fold("E\u0301") == "e"
    assert fold("ABC") == "abc"
    assert fold("") == ""
    assert fold(None) is None
    # Marks that change the letter in other scripts stay.
    assert fold("が") != fold("か")
    assert fold("각") == "각"


def test_every_connection_has_fold(db: Database) -> None:
    with db.read() as conn:
        assert conn.execute("SELECT fold('É'), fold(NULL)").fetchone()[:] == ("e", None)


# Compiled SQL, run against a database


@pytest.fixture(scope="module")
def rows(tmp_path_factory: pytest.TempPathFactory) -> tuple[Database, int]:
    """Four tracks, and statistics for two profiles. Made once, and only read."""
    db = Database(tmp_path_factory.mktemp("filter") / "fig.db")
    migrate(db)
    with db.write() as conn:
        conn.execute(STATS_TABLE)
        alex = make_profile(conn, "Alex")
        sam = make_profile(conn, "Sam")
        first = make_track(
            conn,
            path="Old/Songs/first%_.flac",
            title="Éclair",
            artist="Blink-182",
            album='It\'s "Quoted"',
            album_artist="Various",
            composer="Bach",
            genre="Rock",
            comment="remaster",
            year=1989,
            original_year=1970,
            track_no=1,
            disc_no=1,
            length_ms=239_999,
            bitrate=320,
            sample_rate=44100,
        )
        second = make_track(
            conn,
            path="second.mp3",
            title="100% Pure_Gold",
            artist="Re:Zero",
            year=1990,
            length_ms=240_000,
        )
        third = make_track(conn, path="Old/third.ogg", title="Plain", year=2001)
        fourth = make_track(conn, path="fourth.ogg", title="Nothing")
        conn.executemany(
            "INSERT INTO stats (profile_id, track_id, play_count, skip_count, score, rating)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            [
                (alex, first, 5, 1, 80.4, 9),
                (alex, second, 1, 0, 20.0, 4),
                (alex, third, 0, 2, None, 0),
                (sam, fourth, 9, 9, 99.0, 10),
            ],
        )
    assert [first, second, third, fourth] == [1, 2, 3, 4]
    return db, alex


def run(conn: sqlite3.Connection, node: Node, profile_id: int) -> list[int]:
    where, params = compile_filter(node, profile_id)
    sql = f"SELECT t.id {TRACKS_WITH_STATS} WHERE {where} ORDER BY t.id"
    return [row[0] for row in conn.execute(sql, [profile_id, *params])]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", [1, 2, 3, 4]),
        # Bare words and their six columns, ignoring case and accents.
        ("eclair", [1]),
        ("ÉCLAIR", [1]),
        ("blink-182", [1]),
        ("various", [1]),
        ("bach", [1]),
        ("rock", [1]),
        ('"it\'s"', [1]),
        ("re:zero", [2]),
        ("remaster", []),
        ("third", []),
        ("eclair bach", [1]),
        ("eclair OR plain", [1, 3]),
        ("-eclair", [2, 3, 4]),
        ("--eclair", [1]),
        ("(eclair OR plain) -bach", [3]),
        ("-(eclair OR plain)", [2, 4]),
        ("-(rock bach)", [2, 3, 4]),
        # Characters that SQL patterns treat specially are only themselves.
        ("%", [2]),
        ("_", [2]),
        ("'", [1]),
        (r'"\"quoted\""', [1]),
        ("100%", [2]),
        ("1__%", []),
        # Text columns.
        ("title:ecl", [1]),
        ("title:=ecl", []),
        ("title:=ECLAIR", [1]),
        ("title:!=eclair", [2, 3, 4]),
        ("artist:zero", [2]),
        ("album:quoted", [1]),
        ("albumartist:various", [1]),
        ("albumartist:zero", [2]),
        ("composer:bach", [1]),
        ("genre:rock", [1]),
        ("genre:=", [2, 3, 4]),
        ("comment:master", [1]),
        ("filename:first%_", [1]),
        ("filename:second.mp3", [2]),
        ("filename:=third.ogg", [3]),
        ("filename:songs", []),
        ("filename:old", []),
        # Numbers. An unknown one is not below or above anything.
        # A remaster is found by its original year, the one that is shown.
        ("year:1970", [1]),
        ("year:1989", []),
        ("year:>=1990", [2, 3]),
        ("year:<1990", [1]),
        ("year:<=1990", [1, 2]),
        ("year:>1990", [3]),
        ("year:!=1990", [1, 3, 4]),
        ("-year:>1990", [1, 2, 4]),
        ("originalyear:1970", [1]),
        ("originalyear:2001", [3]),
        ("track:1", [1]),
        ("disc:1", [1]),
        ("length:<4:00", [1]),
        ("length:3:59", [1]),
        ("length:>=4:00", [2]),
        ("length:0", []),
        ("bitrate:>=256", [1]),
        ("samplerate:44100", [1]),
        # Statistics. No row counts as never played.
        ("playcount:0", [3, 4]),
        ("playcount:<5", [2, 3, 4]),
        ("playcount:>0", [1, 2]),
        ("skipcount:0", [2, 4]),
        ("skipcount:>=1", [1, 3]),
        ("score:80", [1]),
        ("score:>50", [1]),
        ("score:<50", [2]),
        ("-score:>50", [2, 3, 4]),
        ("score:0", []),
        # Ratings are typed in stars.
        ("rating:4.5", [1]),
        ("rating:>3", [1]),
        ("rating:<3", [2, 3]),
        ("rating:>=2", [1, 2]),
        ("rating:0", [3, 4]),
        ("rating:<=0", [3, 4]),
        ("rating:>0", [1, 2]),
        ("rating:!=0", [1, 2]),
        ("rating:!=2", [1, 3, 4]),
        ("-rating:>3", [2, 3, 4]),
        ("-rating:<3", [1, 4]),
        ("-(rating:>3 OR rating:<3)", [4]),
        # A value of the wrong type is a word.
        ("year:100%", [2]),
    ],
)
def test_matching(rows: tuple[Database, int], text: str, expected: list[int]) -> None:
    db, alex = rows
    with db.read() as conn:
        assert run(conn, parse_filter(text), alex) == expected


def test_values_are_bound() -> None:
    where, params = compile_filter(parse_filter("""title:"zq'x" zq%_ year:1987"""), 1)
    assert "zq" not in where
    assert "1987" not in where
    assert params == ["zq'x", "zq%_", 1987]


def paren_depth(sql: str) -> int:
    depth = deepest = 0
    for char in sql:
        depth += {"(": 1, ")": -1}.get(char, 0)
        deepest = max(deepest, depth)
    return deepest


@pytest.mark.parametrize(
    "text",
    [
        "(a OR b " * 50 + ")" * 50,
        "(a b OR " * 50 + "c" + ")" * 50,
        "-(a OR b " * 25 + ")" * 25,
        "-(a -(b OR " * 16 + "c" + "))" * 16,
        "a " * 500,
        "a OR " * 200,
        "(a)" * 333,
    ],
)
def test_the_sql_stays_shallow(rows: tuple[Database, int], text: str) -> None:
    """SQLite before 3.46 has a fixed parser stack, and every version limits depth."""
    db, alex = rows
    where, _ = compile_filter(parse_filter(text), alex)
    # One for each of the 50 levels the parser allows, and a few inside a comparison.
    assert paren_depth(where) <= 55
    with db.read() as conn:
        run(conn, parse_filter(text), alex)


def test_any_text_runs(rows: tuple[Database, int]) -> None:
    db, alex = rows
    pieces = [
        *"()-\"':<>=!%_\\ .a1é",
        " ",
        " ",
        "OR",
        "AND",
        "year",
        "title",
        "rating",
        "length",
        "filename",
        "playcount",
        "score",
        "nope",
        "\x00",
        "\ud800",
        "4:00",
        "99999999999999999999",
    ]
    chooser = random.Random(7)
    with db.read() as conn:
        for _ in range(4000):
            text = "".join(chooser.choices(pieces, k=chooser.randint(0, 40)))
            try:
                run(conn, parse_filter(text), alex)
            except Exception as error:
                raise AssertionError(f"failed on {text!r}") from error
