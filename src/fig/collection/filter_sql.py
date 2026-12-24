"""A parsed filter as a parameterized SQL condition.

The column mapping and the comparisons follow Strawberry, src/filterparser/filtertree.cpp,
filtertreeterm.cpp, and the comparators beside them, commit 2bc1a0c94.

Copyright 2012, David Sansome <me@davidsansome.com>
Copyright 2018-2026, Jonas Kvinge <jonas@jkvinge.net>

SPDX-License-Identifier: GPL-3.0-or-later

Every condition on a column is true or false, never NULL, so that NOT means what it says: an
unknown number is not above or below anything, and `-year:>1990` includes it.
"""

from fig.collection.filter_parser import And, Node, Nop, Not, Or, Term
from fig.text import fold

# What a query using compile_filter() selects from. Its one "?" is the profile id.
TRACKS_WITH_STATS = "FROM tracks t LEFT JOIN stats s ON s.track_id = t.id AND s.profile_id = ?"

# Each text field as a column of TRACKS_WITH_STATS. Smart playlists use them too.
TEXT_COLUMNS = {
    "title": "t.title",
    "artist": "t.artist",
    "album": "t.album",
    "albumartist": "t.effective_album_artist",
    "composer": "t.composer",
    "genre": "t.genre",
    "comment": "t.comment",
    # The part of the path after its directory.
    "filename": "substr(t.path,CASE t.directory WHEN '' THEN 1 ELSE length(t.directory)+2 END)",
}

# One call of fold for all of them. The separator keeps a word from matching across two.
_BARE = "||char(31)||".join(
    TEXT_COLUMNS[name] for name in ("title", "artist", "album", "albumartist", "composer", "genre")
)

_NUMBERS = {
    # The year that is shown, so that a remaster is found by the year beside it. The
    # reference compares the file's own year.
    "year": "t.effective_original_year",
    "originalyear": "t.effective_original_year",
    "track": "t.track_no",
    "disc": "t.disc_no",
    "length": "t.length_ms/1000",  # whole seconds, as it is shown
    "bitrate": "t.bitrate",
    "samplerate": "t.sample_rate",
    "playcount": "IFNULL(s.play_count,0)",
    "skipcount": "IFNULL(s.skip_count,0)",
    "score": "round(s.score)",  # as it is shown
    "rating": "s.rating",
}


def compile_filter(node: Node, profile_id: int) -> tuple[str, list[object]]:
    """A WHERE condition for `node`, and the values for its placeholders.

    The query must select from TRACKS_WITH_STATS, and bind the profile id before these values:

        where, params = compile_filter(parse_filter(text), profile_id)
        conn.execute(
            f"SELECT t.id {TRACKS_WITH_STATS} WHERE {where}", [profile_id, *params]
        )

    The join is what limits the statistics to one profile, so `profile_id` does not appear in
    the condition or in its values. The connection must come from Database, which adds `fold`.
    """
    sql, params, _ = _compile(node, negated=False)
    return sql, params


def _compile(node: Node, *, negated: bool) -> tuple[str, list[object], int]:
    """The SQL, its values, and how deep its OR and AND groups nest.

    NOT is moved down to the comparisons, and parentheses are written only around an OR inside
    an AND, deepest first. SQLite before 3.46 has a small, fixed parser stack, and this keeps
    the deepest filter the parser allows far inside it.
    """
    if isinstance(node, Not):
        return _compile(node.child, negated=not negated)
    if isinstance(node, Nop):
        return ("0" if negated else "1"), [], 0
    if isinstance(node, Term):
        sql, params, opposite = _compile_term(node)
        return (f"NOT {sql}" if negated != opposite else sql), params, 0

    joiner = "AND" if isinstance(node, And) != negated else "OR"
    parts: list[tuple[str, list[object], int]] = []
    for child in node.children:
        sql, params, depth = _compile(child, negated=negated)
        if joiner == "AND" and _is_or(child, negated):
            sql, depth = f"({sql})", depth + 1
        parts.append((sql, params, depth))
    parts.sort(key=lambda part: part[2], reverse=True)
    return (
        f" {joiner} ".join(part[0] for part in parts),
        [value for part in parts for value in part[1]],
        parts[0][2],
    )


def _is_or(node: Node, negated: bool) -> bool:
    while isinstance(node, Not):
        node, negated = node.child, not negated
    return isinstance(node, Or if not negated else And)


def _compile_term(term: Term) -> tuple[str, list[object], bool]:
    """The comparison, its values, and whether the term means its opposite."""
    op, opposite = ("=", True) if term.op == "!=" else (term.op, False)

    if isinstance(term.value, str):
        column = _BARE if term.column is None else TEXT_COLUMNS[term.column]
        folded = fold(term.value) or ""
        if op == "=":
            return f"(fold({column})=?)", [folded], opposite
        # instr, not LIKE: "%" and "_" are only themselves.
        return f"(instr(fold({column}),?)>0)", [folded or term.value], opposite

    column = _NUMBERS[str(term.column)]  # only a column holds a number
    # No stars is both "not rated" and a rating of 0.
    if term.column == "rating" and term.value == 0 and op in ("=", "<="):
        return "(IFNULL(s.rating,0)=0)", [], opposite
    # `op` is one of the parser's operators, never the user's text.
    return f"IFNULL({column}{op}?,0)", [term.value], opposite
