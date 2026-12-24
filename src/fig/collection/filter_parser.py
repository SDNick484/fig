"""The filter bar's grammar: words, quotes, OR, parentheses, `-`, and `column:value`.

Ported from Strawberry, src/filterparser/filterparser.cpp, commit 2bc1a0c94.

Copyright 2012, David Sansome <me@davidsansome.com>
Copyright 2018-2026, Jonas Kvinge <jonas@jkvinge.net>
Copyright 2023, Daniel Ostertag <daniel.ostertag@dakes.de>

SPDX-License-Identifier: GPL-3.0-or-later

    or-group  ::= and-group ('OR' and-group)*
    and-group ::= sexpr (['AND'] sexpr)*
    sexpr     ::= sterm | '-' sexpr | '(' or-group ')'
    sterm     ::= [column ':'] [operator] string
    operator  ::= '=' | '==' | '!=' | '!' | '<>' | '<' | '>' | '<=' | '>='

Nothing is ever an error: it is typed into a search box, a character at a time.
"""

import math
import re
from dataclasses import dataclass

MAX_LENGTH = 1000
MAX_DEPTH = 50

TEXT_COLUMNS = frozenset(
    {"title", "artist", "album", "albumartist", "composer", "genre", "comment", "filename"}
)
_SIGNED_COLUMNS = frozenset(
    {"year", "originalyear", "track", "disc", "bitrate", "samplerate", "score"}
)
_COUNT_COLUMNS = frozenset({"playcount", "skipcount"})
COLUMNS = TEXT_COLUMNS | _SIGNED_COLUMNS | _COUNT_COLUMNS | {"length", "rating"}

_OPERATORS = {
    "=": "=",
    "==": "=",
    "!=": "!=",
    "!": "!=",
    "<>": "!=",
    ">": ">",
    ">=": ">=",
    "<": "<",
    "<=": "<=",
}
_INTEGER = re.compile(r"\s*([+-]?[0-9]{1,10})\s*")
_STARS = re.compile(r"\s*\+?([0-9]+(\.[0-9]*)?|\.[0-9]+)\s*")


@dataclass(frozen=True)
class Nop:
    """Nothing to search for. As a whole filter, it matches every track."""


@dataclass(frozen=True)
class Term:
    """One comparison.

    `column` is None for a bare word. `op` is "contains", "=", "!=", ">", ">=", "<", or "<=".
    `value` is text for a text column or a bare word, seconds for `length`, half stars for
    `rating`, and otherwise a whole number.
    """

    column: str | None
    op: str
    value: str | int | float


@dataclass(frozen=True)
class Not:
    child: "Node"


@dataclass(frozen=True)
class And:
    children: tuple["Node", ...]


@dataclass(frozen=True)
class Or:
    children: tuple["Node", ...]


Node = Nop | Term | Not | And | Or


class _TooDeep(Exception):
    pass


def parse_filter(text: str) -> Node:
    """The tree for a filter. It never fails, and it leaves out an unfinished part.

    Text over MAX_LENGTH characters, or nested deeper than MAX_DEPTH, is one plain word.
    """
    # A lone surrogate cannot be given to SQLite.
    text = text.encode("utf-8", "replace").decode("utf-8")
    if len(text) <= MAX_LENGTH:
        try:
            return _Parser(text).parse_or_group()
        except _TooDeep:
            pass
    plain = text.strip()
    return Term(None, "contains", plain) if plain else Nop()


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0
        self.depth = 0  # parentheses; a ")" outside all of them is ignored
        self.nesting = 0  # parentheses and "-"
        self.pending_or = False  # an OR was read and is not yet used

    def peek(self) -> str:
        """The next character, or "" at the end."""
        return self.text[self.pos : self.pos + 1]

    def advance(self) -> None:
        while self.peek().isspace():
            self.pos += 1

    def is_or_operator(self) -> bool:
        if not self.text.startswith("OR", self.pos):
            return False
        after = self.text[self.pos + 2 : self.pos + 3]
        return after == "" or after.isspace() or after in "-()"

    def check_or(self, *, step_over: bool = True) -> bool:
        if not self.pending_or:
            if not self.is_or_operator():
                return False
            self.pos += 2
            self.pending_or = True
        if step_over:
            self.pending_or = False
            self.advance()
        return True

    def check_and(self) -> None:
        if not self.text.startswith("AND", self.pos):
            return
        after = self.text[self.pos + 3 : self.pos + 4]
        if after.isspace() or after in ("-", "("):
            self.pos += 3
            self.advance()

    def parse_or_group(self) -> Node:
        children: list[Node] = []
        self.advance()
        more = self.peek() != ""
        while more:
            child = self.parse_and_group()
            if not isinstance(child, Nop):
                children.append(child)
            self.advance()
            more = self.check_or()
            while more and self.check_or():
                pass
        if not children:
            return Nop()
        return children[0] if len(children) == 1 else Or(tuple(children))

    def parse_and_group(self) -> Node:
        children: list[Node] = []
        self.advance()
        while self.peek():
            child = self.parse_expression()
            if not isinstance(child, Nop):
                children.append(child)
            self.advance()
            if self.peek() == ")":
                if self.depth > 0:
                    break
                self.pos += 1
                self.advance()
            if self.check_or(step_over=False):
                break
            self.check_and()
        if not children:
            return Nop()
        return children[0] if len(children) == 1 else And(tuple(children))

    def parse_expression(self) -> Node:
        self.advance()
        opening = self.peek()
        if opening == "":
            return Nop()
        if opening not in "(-":
            return self.parse_term()
        self.nesting += 1
        if self.nesting > MAX_DEPTH:
            raise _TooDeep
        self.pos += 1
        self.advance()
        node = self.parse_group() if opening == "(" else self.parse_negation()
        self.nesting -= 1
        return node

    def parse_group(self) -> Node:
        self.depth += 1
        node = self.parse_or_group()
        self.depth -= 1
        self.advance()
        if self.peek() == ")":
            self.pos += 1
        return node

    def parse_negation(self) -> Node:
        while self.depth == 0 and self.peek() == ")":
            self.pos += 1
            self.advance()
        # In "- OR a" the OR is still the operator, and the "-" is unfinished.
        if self.check_or(step_over=False):
            return Nop()
        child = self.parse_expression()
        return child if isinstance(child, Nop) else Not(child)

    def parse_term(self) -> Node:
        column = ""
        prefix = ""
        buf: list[str] = []
        in_quotes = after_operator = space_after_operator = False

        while self.pos < len(self.text):
            char = self.text[self.pos]
            if after_operator:
                if char.isspace():
                    space_after_operator = True
                    self.pos += 1
                    continue
                if char == ")" and self.depth == 0:
                    self.pos += 1
                    continue
                after_operator = False
                if space_after_operator and self.is_or_operator():
                    break
                space_after_operator = False
            if in_quotes:
                following = self.text[self.pos + 1 : self.pos + 2]
                if char == "\\" and following in ('"', "\\"):
                    self.pos += 1
                    buf.append(following)
                elif char == '"':
                    in_quotes = False
                else:
                    buf.append(char)
            elif char == '"':
                in_quotes = True
            elif char == ":" and not column and "".join(buf).lower() in COLUMNS:
                column = "".join(buf).lower()
                buf.clear()
                prefix = ""
                after_operator = True
            elif char.isspace() or char in "()":
                break
            elif buf:
                buf.append(char)
            elif not prefix and char in "<>=!":
                prefix = char
                after_operator = True
            elif len(prefix) == 1 and prefix + char in _OPERATORS:
                prefix += char
                after_operator = True
            else:
                buf.append(char)
            self.pos += 1

        return _term(column, _OPERATORS.get(prefix), "".join(buf))


def _term(column: str, op: str | None, value: str) -> Node:
    # Only `column:=` in a text column searches for nothing, for the tracks where it is empty.
    if not value:
        return Term(column, "=", "") if op == "=" and column in TEXT_COLUMNS else Nop()
    if column in TEXT_COLUMNS:
        return Term(column, op if op in ("=", "!=") else "contains", value)
    if column:
        number = _number(column, value, op or "=")
        if number is not None:
            return Term(column, op or "=", number)
    # A bare word, or a value that is not the column's type.
    return Term(None, "contains", value)


def _number(column: str, value: str, op: str) -> int | float | None:
    if column == "length":
        return _seconds(value)
    if column == "rating":
        match = _STARS.fullmatch(value)
        if match is None or float(match[1]) > 5:
            return None
        half_stars = float(match[1]) * 2
        # A rating is a whole number of half stars, so equality needs one too.
        return math.floor(half_stars + 0.5) if op in ("=", "!=") else half_stars
    match = _INTEGER.fullmatch(value)
    if match is None:
        return None
    number = int(match[1])
    lowest = 0 if column in _COUNT_COLUMNS else -(2**31)
    highest = 2**32 - 1 if column in _COUNT_COLUMNS else 2**31 - 1
    return number if lowest <= number <= highest else None


def _seconds(value: str) -> int | None:
    """`[[h:]m:]s` as seconds, ignoring spaces. Each part may be empty or above 59."""
    seconds = part = colons = 0
    for char in value:
        if char.isdecimal():
            part = part * 10 + int(char)
        elif char == ":":
            colons += 1
            if colons > 2:
                return None
            seconds, part = seconds * 60 + part, 0
        elif not char.isspace():
            return None
    seconds = seconds * 60 + part
    return seconds if seconds < 2**63 else None
