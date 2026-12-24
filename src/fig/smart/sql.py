"""The tracks that rules find, as one parameterized query.

The model is ported from Strawberry, src/smartplaylists/smartplaylistsearchterm.cpp and
smartplaylistsearch.cpp, commit 2bc1a0c94.

Copyright 2010, David Sansome <me@davidsansome.com>
Copyright 2022-2026, Jonas Kvinge <jonas@jkvinge.net>

SPDX-License-Identifier: GPL-3.0-or-later

It differs from the reference here. Text ignores case and accents, and "%" and "_" are only
themselves. An unknown number or date matches no comparison, except that the negative
operators (notEquals and notInLast) include it, so a track never played was not played lately.
"""

import calendar
import json
import random
import sqlite3
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta

from fig.collection.filter_sql import TEXT_COLUMNS, TRACKS_WITH_STATS
from fig.smart.rules import Rules, Term
from fig.text import fold

_TEXT = {
    name: TEXT_COLUMNS[name.lower()]
    for name in (
        "title",
        "artist",
        "albumArtist",
        "album",
        "genre",
        "composer",
        "comment",
        "filename",
    )
}

_NUMBERS = {
    "year": "t.effective_original_year",
    "trackNo": "t.track_no",
    "discNo": "t.disc_no",
    "length": "t.length_ms/1000",  # whole seconds, as it is shown
    "bitrate": "t.bitrate",
    "playCount": "IFNULL(s.play_count,0)",
    "skipCount": "IFNULL(s.skip_count,0)",
    "score": "round(s.score)",  # as it is shown
    "rating": "s.rating",
}

_DATES = {
    "addedAt": "t.added_at",
    "firstPlayed": "s.first_played",
    "lastPlayed": "s.last_played",
}

# Each takes the folded column, and binds the folded value once for each "?".
_TEXT_TESTS = {
    "contains": "instr({},?)>0",
    "notContains": "instr({},?)=0",
    "startsWith": "instr({},?)=1",
    "endsWith": "substr({},-length(?))=?",
    "equals": "{}=?",
    "notEquals": "{}<>?",
}

_SECONDS = {"hours": 3600, "days": 86_400, "weeks": 604_800}


def _ago(now: int, amount: int, unit: str) -> int:
    """The time `amount` units before `now`. Months and years are calendar steps in UTC."""
    if unit in _SECONDS:
        return now - amount * _SECONDS[unit]
    then = datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=now)
    months = then.year * 12 + then.month - 1 - amount * (12 if unit == "years" else 1)
    year, month = divmod(months, 12)
    if year < 1:  # before the calendar, and so before every track
        return -(2**62)
    # One month before 31 March is the last day of February.
    day = min(then.day, calendar.monthrange(year, month + 1)[1])
    return int(then.replace(year=year, month=month + 1, day=day).timestamp())


def _condition(term: Term, now: int) -> tuple[str, list[object]]:
    """One term's test, and the values for its placeholders."""
    if term.field in _TEXT:
        column = _TEXT[term.field]
        if term.op == "empty":
            return f"{column}=''", []
        if term.op == "notEmpty":
            return f"{column}<>''", []
        test = _TEXT_TESTS[term.op]
        # A value of nothing but accents folds to nothing, which every text holds.
        value = fold(str(term.value)) or term.value
        return test.format(f"fold({column})"), [value] * test.count("?")

    if term.field in _NUMBERS:
        column = _NUMBERS[term.field]
        # No stars is both "not rated" and a rating of 0, as in the filter.
        if term.field == "rating" and term.value == 0 and term.op in ("equals", "notEquals"):
            column = f"IFNULL({column},0)"
        # IS NOT is true of an unknown value, which "<>" is not.
        op = {"equals": "=", "notEquals": " IS NOT ", "greater": ">", "less": "<"}[term.op]
        return f"{column}{op}?", [term.value]

    column = _DATES[term.field]
    if term.op == "between":
        return f"{column} BETWEEN ? AND ?", [term.value, term.value2]
    cutoff = _ago(now, int(term.value or 0), str(term.value2))
    if term.op == "inLast":
        return f"{column}>=?", [cutoff]
    return f"({column} IS NULL OR {column}<?)", [cutoff]


def _order(field: str, descending: bool) -> str:
    if field in _TEXT:
        value = f"nullif(fold({_TEXT[field]}),'')"
    else:
        value = _NUMBERS.get(field) or _DATES[field]
        if field == "score":
            value = "s.score"  # finer than it is shown
    # Unknown values come last in both directions, and equal ones go by track id.
    return f"{value} {'DESC' if descending else 'ASC'} NULLS LAST, t.id"


def _where(rules: Rules, profile_id: int, now: int | None) -> tuple[str, list[object]]:
    """What a query selects from to find the matches of `rules`, and the values for it."""
    now = int(time.time()) if now is None else now
    where = "t.missing_since IS NULL"
    params: list[object] = [profile_id]
    if rules.terms:
        tests = [_condition(term, now) for term in rules.terms]
        joiner = " AND " if rules.match == "all" else " OR "
        where += f" AND ({joiner.join(sql for sql, _ in tests)})"
        params += [value for _, values in tests for value in values]
    # Every part of the text is from the tables above. The user's values are all bound.
    return f"{TRACKS_WITH_STATS} WHERE {where}", params


def _sorted_by(rules: Rules) -> str:
    """The ORDER BY of `rules`. A random order starts from the ids in turn, so a seed fixes it."""
    return "t.id" if rules.sort is None else _order(rules.sort.field, rules.sort.descending)


def matching_ids(
    conn: sqlite3.Connection,
    rules: Rules,
    profile_id: int,
    *,
    now: int | None = None,
    seed: int | None = None,
) -> list[int]:
    """The ids of the tracks that `rules` find for one profile, sorted and limited.

    `now` is the time that "in the last" counts back from. `seed` fixes a random order,
    which is otherwise new each call. The connection must come from Database, which adds `fold`.
    """
    source, params = _where(rules, profile_id, now)
    query = f"SELECT t.id {source} ORDER BY {_sorted_by(rules)}"
    ids = [row["id"] for row in conn.execute(query, params)]
    if rules.sort is None:
        random.Random(seed).shuffle(ids)  # noqa: S311
    return ids[: rules.limit]


def next_ids(
    conn: sqlite3.Connection,
    rules: Rules,
    profile_id: int,
    *,
    count: int,
    upcoming: Sequence[int],
    recent: Sequence[int],
    now: int | None = None,
    seed: int | None = None,
) -> list[int]:
    """Up to `count` songs to play next when `rules` are played endlessly.

    These are matches in the rules' order that are neither in `upcoming` (the song playing
    and those after it) nor in `recent` (what the list has added, oldest first). If there are
    too few, matches from `recent` follow, those added longest ago first, still without
    `upcoming`. The limit of the rules is not used. `now` and `seed` are as in matching_ids.
    """
    source, params = _where(rules, profile_id, now)
    query = f"SELECT t.id {source} AND t.id NOT IN (SELECT value FROM json_each(?))"  # noqa: S608
    query += f" ORDER BY {_sorted_by(rules)}"
    params_new = [*params, json.dumps([*upcoming, *recent])]
    if rules.sort is None:
        ids = [row["id"] for row in conn.execute(query, params_new)]
        picks = random.Random(seed).sample(ids, min(count, len(ids)))  # noqa: S311
    else:
        picks = [row["id"] for row in conn.execute(f"{query} LIMIT ?", [*params_new, count])]
    if len(picks) == count:
        return picks

    query = f"SELECT t.id {source} AND t.id IN (SELECT value FROM json_each(?))"  # noqa: S608
    found = {row["id"] for row in conn.execute(query, [*params, json.dumps(list(recent))])}
    found.difference_update(upcoming)
    # A song that the list added more than once counts from the last time.
    latest_first = dict.fromkeys(reversed(recent))
    back = [track_id for track_id in reversed(latest_first) if track_id in found]
    return picks + back[: count - len(picks)]
