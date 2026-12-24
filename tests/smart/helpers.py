"""What the smart playlist tests share."""

from datetime import UTC, datetime
from typing import Any

from fig.db import Database
from fig.smart.rules import parse_rules
from fig.smart.sql import matching_ids
from tests.factories import make_profile, make_track

NOW = int(datetime(2026, 3, 31, 12, 0, tzinfo=UTC).timestamp())


def at(year: int, month: int, day: int, hour: int = 12) -> int:
    return int(datetime(year, month, day, hour, tzinfo=UTC).timestamp())


def rules(
    *terms: tuple[Any, ...],
    match: str = "all",
    sort: object = None,
    limit: int | None = None,
) -> dict[str, object]:
    """Rules as a client sends them. A term is (field, op[, value[, value2]])."""
    keys = ("field", "op", "value", "value2")
    return {
        "match": match,
        "terms": [dict(zip(keys, term, strict=False)) for term in terms],
        "sort": sort or {"field": "title", "descending": False},
        "limit": limit,
    }


class Library:
    def __init__(self, db: Database) -> None:
        self.db = db
        with db.write() as conn:
            self.profile = make_profile(conn, "Alex")

    def track(self, **columns: object) -> int:
        with self.db.write() as conn:
            return make_track(conn, **columns)

    def stats(self, track_id: int, profile: int | None = None, **columns: object) -> None:
        row = {"profile_id": profile or self.profile, "track_id": track_id, **columns}
        with self.db.write() as conn:
            conn.execute(
                f"INSERT INTO stats ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})",  # noqa: S608
                list(row.values()),
            )

    def find(self, raw: dict[str, object], *, seed: int | None = None) -> list[int]:
        with self.db.read() as conn:
            return matching_ids(conn, parse_rules(raw), self.profile, now=NOW, seed=seed)
