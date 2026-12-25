"""Provider answers, kept in the provider_cache table.

Found does not expire, and not found does after 30 days, except for the kinds in _SECONDS.
"""

import json
import sqlite3
import time
from collections.abc import Callable, Iterable
from dataclasses import asdict, fields
from typing import Any

from fig.db import Database
from fig.providers.base import (
    CoverPayload,
    Found,
    LyricsPayload,
    NotFound,
    SimilarPayload,
    WikiPayload,
)

_DAY = 24 * 3600
NOT_FOUND_SECONDS = 30 * _DAY
# By kind, for found and for not found.
_SECONDS = {"similar": (90 * _DAY, 7 * _DAY)}

type _Stored = LyricsPayload | WikiPayload | SimilarPayload
_STORED: dict[str, type[_Stored]] = {
    cls.__name__: cls for cls in (LyricsPayload, WikiPayload, SimilarPayload)
}


def _encode(value: object) -> str | None:
    """JSON for a payload, or None for a cover, whose bytes are not stored."""
    if isinstance(value, CoverPayload):
        return None
    if not isinstance(value, LyricsPayload | WikiPayload | SimilarPayload):
        raise TypeError(f"{type(value).__name__} is not a payload")
    cls = type(value)
    return json.dumps({"type": cls.__name__, "version": cls.VERSION, "fields": asdict(value)})


def _decode(text: str) -> _Stored | None:
    """The payload, or None when the row was written for another payload class."""
    try:
        stored: Any = json.loads(text)
        cls = _STORED[stored["type"]]
        values = stored["fields"]
        if stored["version"] != cls.VERSION or set(values) != {f.name for f in fields(cls)}:
            return None
        return cls(**values)
    except (ValueError, KeyError, TypeError):
        return None


def _answer(row: sqlite3.Row, now: float) -> Found[object] | NotFound | None:
    if row["expires_at"] is not None and row["expires_at"] <= now:
        return None
    if not row["found"]:
        return NotFound()
    payload = None if row["payload"] is None else _decode(row["payload"])
    return None if payload is None else Found(payload)


def cached_answers(
    conn: sqlite3.Connection, provider: str, keys: Iterable[str], now: float
) -> dict[str, Found[object] | NotFound]:
    """The answers for those of `keys` that ProviderCache.get() has one for, read at once."""
    rows = conn.execute(
        "SELECT key, found, payload, expires_at FROM provider_cache"
        " WHERE provider = ? AND key IN (SELECT value FROM json_each(?))",
        (provider, json.dumps(list(keys))),
    )
    answers = ((row["key"], _answer(row, now)) for row in rows)
    return {key: answer for key, answer in answers if answer is not None}


class ProviderCache:
    def __init__(self, db: Database, now: Callable[[], float] = time.time) -> None:
        self._db = db
        self._now = now

    def get(self, provider: str, key: str) -> Found[object] | NotFound | None:
        """The cached answer, or None when the provider has to be asked.

        A found cover is None too, because only asking again gets its bytes.
        """
        with self._db.read() as conn:
            row = conn.execute(
                "SELECT found, payload, expires_at FROM provider_cache"
                " WHERE provider = ? AND key = ?",
                (provider, key),
            ).fetchone()
        return None if row is None else _answer(row, self._now())

    def not_found(self, provider: str) -> set[str]:
        """Every key for which "not found" is still remembered."""
        with self._db.read() as conn:
            rows = conn.execute(
                "SELECT key FROM provider_cache WHERE provider = ? AND NOT found"
                " AND (expires_at IS NULL OR expires_at > ?)",
                (provider, self._now()),
            )
            return {row["key"] for row in rows}

    def put(
        self, provider: str, key: str, result: Found[object] | NotFound, kind: str = ""
    ) -> None:
        found = isinstance(result, Found)
        payload = _encode(result.value) if isinstance(result, Found) else None
        seconds = _SECONDS.get(kind, (None, NOT_FOUND_SECONDS))[0 if found else 1]
        expires = None if seconds is None else int(self._now()) + seconds
        with self._db.write() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO provider_cache (provider, key, found, payload, expires_at)"
                " VALUES (?, ?, ?, ?, ?)",
                (provider, key, found, payload, expires),
            )
