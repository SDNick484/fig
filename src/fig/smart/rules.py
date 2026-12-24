"""The rules of a smart playlist, and which of them are accepted.

The model is ported from Strawberry, src/smartplaylists/smartplaylistsearchterm.cpp and
smartplaylistsearch.cpp, commit 2bc1a0c94.

Copyright 2010, David Sansome <me@davidsansome.com>
Copyright 2022-2026, Jonas Kvinge <jonas@jkvinge.net>

SPDX-License-Identifier: GPL-3.0-or-later
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

MOST_TERMS = 50
LONGEST_TEXT = 500
MOST_TRACKS = 10_000
# Above any year, size, or time, and far inside SQLite's integers.
LARGEST_NUMBER = 10**12

TEXT_FIELDS = (
    "title",
    "artist",
    "albumArtist",
    "album",
    "genre",
    "composer",
    "comment",
    "filename",
)
NUMBER_FIELDS = (
    "year",
    "trackNo",
    "discNo",
    "length",
    "bitrate",
    "playCount",
    "skipCount",
    "score",
    "rating",
)
DATE_FIELDS = ("addedAt", "firstPlayed", "lastPlayed")

TEXT_OPS = (
    "contains",
    "notContains",
    "startsWith",
    "endsWith",
    "equals",
    "notEquals",
    "empty",
    "notEmpty",
)
NUMBER_OPS = ("equals", "notEquals", "greater", "less")
DATE_OPS = ("inLast", "notInLast", "between")
UNITS = ("hours", "days", "weeks", "months", "years")

_OPS = {
    **dict.fromkeys(TEXT_FIELDS, TEXT_OPS),
    **dict.fromkeys(NUMBER_FIELDS, NUMBER_OPS),
    **dict.fromkeys(DATE_FIELDS, DATE_OPS),
}


class RuleError(Exception):
    """Rules that are not accepted. `term` is the index of the term at fault, if one is."""

    def __init__(self, message: str, term: int | None = None) -> None:
        super().__init__(message, term)
        self.message = message
        self.term = term


@dataclass(frozen=True, slots=True)
class Term:
    field: str
    op: str
    value: str | int | None
    value2: str | int | None = None  # the unit of inLast, or the end of between

    def to_json(self) -> dict[str, object]:
        term: dict[str, object] = {"field": self.field, "op": self.op, "value": self.value}
        if self.value2 is not None:
            term["value2"] = self.value2
        return term


@dataclass(frozen=True, slots=True)
class Sort:
    field: str
    descending: bool


@dataclass(frozen=True, slots=True)
class Rules:
    match: Literal["all", "any", "everything"]
    terms: tuple[Term, ...]
    sort: Sort | None  # None is a random order
    limit: int | None

    def to_json(self) -> dict[str, object]:
        """The rules as they are stored and shown."""
        return {
            "match": self.match,
            "terms": [term.to_json() for term in self.terms],
            "sort": (
                "random"
                if self.sort is None
                else {"field": self.sort.field, "descending": self.sort.descending}
            ),
            "limit": self.limit,
        }


def _whole(value: object, most: int = LARGEST_NUMBER) -> int | None:
    """`value` as a whole number from 0 to `most`, or None if it is not one."""
    # A bool is an int in Python, and not a number here. NaN fails the range.
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    if not 0 <= value <= most or value != int(value):
        return None
    return int(value)


def _is_text(value: object) -> bool:
    """Whether SQLite can hold `value` and compare all of it."""
    if not isinstance(value, str) or not 0 < len(value) <= LONGEST_TEXT or "\0" in value:
        return False
    try:
        value.encode()
    except UnicodeEncodeError:  # half of a surrogate pair
        return False
    return True


def _term(raw: object, index: int) -> Term:
    if not isinstance(raw, Mapping):
        raise RuleError("A rule must have a field, an operator, and a value", index)
    field, op = raw.get("field"), raw.get("op")
    if not isinstance(field, str) or field not in _OPS:
        raise RuleError("There is no such field", index)
    if not isinstance(op, str) or op not in _OPS[field]:
        raise RuleError("That operator does not fit this field", index)
    value, value2 = raw.get("value"), raw.get("value2")

    if field in TEXT_FIELDS:
        if op in ("empty", "notEmpty"):
            return Term(field, op, None)
        if not _is_text(value):
            raise RuleError(f"Enter 1 to {LONGEST_TEXT} characters of text", index)
        return Term(field, op, str(value))

    if field in NUMBER_FIELDS:
        most = 10 if field == "rating" else LARGEST_NUMBER
        number = _whole(value, most)
        if number is None:
            limit = " from 0 to 10" if field == "rating" else ", 0 or more"
            raise RuleError(f"Enter a whole number{limit}", index)
        return Term(field, op, number)

    start = _whole(value)
    if op == "between":
        end = _whole(value2)
        if start is None or end is None or start > end:
            raise RuleError("Enter two dates, the earlier one first", index)
        return Term(field, op, start, end)
    if start is None:
        raise RuleError("Enter a whole number, 0 or more", index)
    if not isinstance(value2, str) or value2 not in UNITS:
        raise RuleError("Choose hours, days, weeks, months, or years", index)
    return Term(field, op, start, value2)


def _sort(raw: object) -> Sort | None:
    if raw == "random":
        return None
    if isinstance(raw, Mapping):
        field, descending = raw.get("field"), raw.get("descending")
        if isinstance(field, str) and field in _OPS and isinstance(descending, bool):
            return Sort(field, descending)
    raise RuleError("Choose a field to sort by, or a random order")


def parse_rules(raw: object) -> Rules:
    """Check rules that came as JSON, or raise RuleError."""
    if not isinstance(raw, Mapping):
        raise RuleError("The rules must be an object")
    match = raw.get("match")
    if match not in ("all", "any", "everything"):
        raise RuleError("Choose to match all rules, any rule, or every track")

    terms: tuple[Term, ...] = ()
    # "everything" looks at no term, so what is left of them is neither checked nor kept.
    if match != "everything":
        listed = raw.get("terms")
        if not isinstance(listed, list) or not listed:
            raise RuleError("Add a rule, or match every track")
        if len(listed) > MOST_TERMS:
            raise RuleError(f"There can be at most {MOST_TERMS} rules")
        terms = tuple(_term(term, index) for index, term in enumerate(listed))

    sort = _sort(raw.get("sort"))
    limit = raw.get("limit")
    if limit is not None:
        limit = _whole(limit, MOST_TRACKS)
        if not limit:
            raise RuleError(f"The limit must be from 1 to {MOST_TRACKS:,}, or none")
    return Rules(match, terms, sort, limit)
