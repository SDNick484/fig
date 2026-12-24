"""Which rules are accepted."""

from typing import Any

import pytest

from fig.smart.rules import RuleError, parse_rules
from tests.smart.helpers import rules

TEXT = ["contains", "notContains", "startsWith", "endsWith", "equals", "notEquals"]
NUMBER = ["equals", "notEquals", "greater", "less"]
TEXT_FIELDS = [
    "title",
    "artist",
    "albumArtist",
    "album",
    "genre",
    "composer",
    "comment",
    "filename",
]
NUMBER_FIELDS = [
    "year",
    "trackNo",
    "discNo",
    "length",
    "bitrate",
    "playCount",
    "skipCount",
    "score",
    "rating",
]
DATE_FIELDS = ["addedAt", "firstPlayed", "lastPlayed"]


def refused(raw: object) -> int | None:
    with pytest.raises(RuleError) as error:
        parse_rules(raw)
    assert error.value.message
    return error.value.term


@pytest.mark.parametrize("field", TEXT_FIELDS)
def test_text_operators(field: str) -> None:
    for op in TEXT:
        parse_rules(rules((field, op, "a")))
    for op in ("empty", "notEmpty"):
        parse_rules(rules((field, op, None)))
    for op in ("greater", "less", "inLast", "between"):
        assert refused(rules((field, op, 1, 2))) == 0


@pytest.mark.parametrize("field", NUMBER_FIELDS)
def test_number_operators(field: str) -> None:
    for op in NUMBER:
        parse_rules(rules((field, op, 1)))
    for op in ("contains", "empty", "inLast", "between"):
        assert refused(rules((field, op, 1, 2))) == 0


@pytest.mark.parametrize("field", DATE_FIELDS)
def test_date_operators(field: str) -> None:
    for unit in ("hours", "days", "weeks", "months", "years"):
        parse_rules(rules((field, "inLast", 1, unit)))
        parse_rules(rules((field, "notInLast", 1, unit)))
    parse_rules(rules((field, "between", 100, 200)))
    for op in ("contains", "empty", "equals", "greater"):
        assert refused(rules((field, op, 1, 2))) == 0


@pytest.mark.parametrize(
    "term",
    [
        ("nope", "equals", 1),
        (1, "equals", 1),
        ("title", "nope", "a"),
        ("title", [], "a"),
        ("title", "contains", ""),
        ("title", "contains", None),
        ("title", "contains", 3),
        ("title", "contains", "a" * 501),
        ("title", "contains", "a\x00"),
        ("title", "contains", "\ud800"),
        ("year", "equals", "1990"),
        ("year", "equals", None),
        ("year", "equals", True),
        ("year", "equals", 1990.5),
        ("year", "equals", -1),
        ("year", "equals", 10**30),
        ("year", "equals", float("inf")),
        ("year", "equals", float("nan")),
        ("rating", "equals", 11),
        ("addedAt", "inLast", 1),
        ("addedAt", "inLast", 1, "decades"),
        ("addedAt", "inLast", 1, []),
        ("addedAt", "inLast", 1.5, "days"),
        ("addedAt", "inLast", -1, "days"),
        ("addedAt", "inLast", "1", "days"),
        ("addedAt", "between", 100),
        ("addedAt", "between", 200, 100),
        ("addedAt", "between", "100", "200"),
    ],
)
def test_a_bad_term_is_named_by_its_index(term: tuple[Any, ...]) -> None:
    assert refused(rules(("title", "contains", "fine"), term)) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"match": "some"},
        {"match": None},
        {"terms": None},
        {"terms": []},
        {"terms": [{"field": "title", "op": "empty"}] * 51},
        {"sort": None},
        {"sort": "shuffle"},
        {"sort": {"field": "nope", "descending": False}},
        {"sort": {"field": [], "descending": False}},
        {"sort": {"field": "title", "descending": "no"}},
        {"limit": 0},
        {"limit": 10_001},
        {"limit": 1.5},
        {"limit": True},
        {"limit": "10"},
    ],
)
def test_a_problem_with_the_whole_names_no_term(change: dict[str, object]) -> None:
    assert refused({**rules(("title", "empty")), **change}) is None


@pytest.mark.parametrize("raw", [None, "rules", 3, []])
def test_rules_must_be_an_object(raw: object) -> None:
    assert refused(raw) is None


def test_a_term_must_be_an_object() -> None:
    assert refused({**rules(), "terms": ["title"]}) == 0


def test_the_limits_themselves_are_accepted() -> None:
    parse_rules(rules(*[("title", "contains", "a" * 500)] * 50, limit=10_000))
    parse_rules(rules(("title", "empty"), limit=1))


def test_what_is_kept() -> None:
    raw = rules(
        ("title", "empty", "ignored", "ignored"),
        ("year", "equals", 1990.0, 7),
        ("addedAt", "inLast", 2, "weeks"),
        ("lastPlayed", "between", 1, 2),
        sort="random",
        limit=5,
    )
    assert parse_rules({**raw, "extra": 1}).to_json() == {
        "match": "all",
        "terms": [
            {"field": "title", "op": "empty", "value": None},
            {"field": "year", "op": "equals", "value": 1990},
            {"field": "addedAt", "op": "inLast", "value": 2, "value2": "weeks"},
            {"field": "lastPlayed", "op": "between", "value": 1, "value2": 2},
        ],
        "sort": "random",
        "limit": 5,
    }


def test_everything_drops_the_terms() -> None:
    raw = rules(("title", "contains", ""), match="everything")
    assert parse_rules(raw).to_json()["terms"] == []
