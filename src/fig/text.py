"""Text comparison shared by Python and SQL."""

import sqlite3
import unicodedata
from functools import lru_cache

# The blocks of combining accents for Latin, Greek, and Cyrillic. Marks of other scripts, such as
# the Japanese voicing marks, make a different letter and stay.
_ACCENTS = dict.fromkeys([*range(0x0300, 0x0370), *range(0x1AB0, 0x1B00), *range(0x1DC0, 0x1E00)])


@lru_cache(maxsize=65536)
def _fold_unicode(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.casefold())
    return unicodedata.normalize("NFC", decomposed.translate(_ACCENTS))


def fold(value: str | None) -> str | None:
    """`value` without differences of case or accents, so that É and e are equal.

    It runs for every row a filter looks at, so ASCII takes a short way.
    """
    if value is None:
        return None
    return value.lower() if value.isascii() else _fold_unicode(value)


def register_functions(conn: sqlite3.Connection) -> None:
    """Give a connection the SQL functions that queries use."""
    conn.create_function("fold", 1, fold, deterministic=True)
