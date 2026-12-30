"""The house's radio stations.

Every function takes the connection of a transaction that the caller holds, and those
that change something need `db.write()`. Its lock is held from the start, so what one
of them has checked still holds when it writes.

A removed station stays for a while, so that Undo can bring it back without asking
the station again. It keeps the position that it had.
"""

import sqlite3
import time
import unicodedata
from dataclasses import dataclass
from typing import cast

from fig.errors import ApiError
from fig.radio.fetch import MAX_NAME, Kind

MOST_STATIONS = 200
KEPT_SECONDS = 24 * 60 * 60  # how long a removed station is sure to be there
_LARGEST_ID = 2**63 - 1  # SQLite integers are 64 bit


@dataclass(frozen=True)
class StationRow:
    id: int
    name: str
    address: str  # for the server only, never for an answer
    kind: Kind
    bitrate: int | None


def clean(name: str) -> str | None:
    """A name that someone typed, without control characters and the space around it.

    Empty if nothing is left, and None if it is too long.
    """
    kept = "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cs", "Zl", "Zp"))
    kept = kept.strip()
    return kept if len(kept) <= MAX_NAME else None


def list_all(conn: sqlite3.Connection) -> list[StationRow]:
    """In order, without the removed ones."""
    rows = conn.execute(
        "SELECT id, name, address, kind, bitrate FROM radio_stations"
        " WHERE removed_at IS NULL ORDER BY position, id"
    )
    return [StationRow(**dict(row)) for row in rows]


def find(conn: sqlite3.Connection, station_id: int) -> StationRow | None:
    """The station with its address. A removed one is as absent as none."""
    if not 0 < station_id <= _LARGEST_ID:
        return None
    row = conn.execute(
        "SELECT id, name, address, kind, bitrate FROM radio_stations"
        " WHERE id = ? AND removed_at IS NULL",
        (station_id,),
    ).fetchone()
    return None if row is None else StationRow(**dict(row))


def _missing() -> ApiError:
    return ApiError(404, "not_found", "No such station")


def _get(conn: sqlite3.Connection, station_id: int) -> StationRow:
    station = find(conn, station_id)
    if station is None:
        raise _missing()
    return station


def _order(conn: sqlite3.Connection) -> list[int]:
    return [station.id for station in list_all(conn)]


def _number(conn: sqlite3.Connection, ids: list[int]) -> None:
    conn.executemany(
        "UPDATE radio_stations SET position = ? WHERE id = ?",
        [(position, station_id) for position, station_id in enumerate(ids)],
    )


def _check_room(conn: sqlite3.Connection, address: str) -> None:
    """Refuse an address that is in the list, and a station more than it may hold."""
    same = conn.execute(
        "SELECT 1 FROM radio_stations WHERE address = ? AND removed_at IS NULL", (address,)
    ).fetchone()
    if same is not None:
        raise ApiError(409, "station_exists", "This station is in the list already")
    if len(_order(conn)) >= MOST_STATIONS:
        raise ApiError(
            409, "too_many_stations", f"The list holds {MOST_STATIONS} stations, which is the most"
        )


def add(
    conn: sqlite3.Connection, name: str, address: str, kind: Kind, bitrate: int | None
) -> StationRow:
    """Add a station after the others. `address` is one that the fetcher gave."""
    _check_room(conn, address)
    cursor = conn.execute(
        "INSERT INTO radio_stations (name, address, kind, bitrate, position, added_at)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        (name, address, kind, bitrate, len(_order(conn)), int(time.time())),
    )
    return _get(conn, cast(int, cursor.lastrowid))  # set by the insert above


def change(
    conn: sqlite3.Connection, station_id: int, name: str | None, position: int | None
) -> StationRow:
    """Rename a station, move it, or both. A position past the end means the end."""
    _get(conn, station_id)
    if name is not None:
        conn.execute("UPDATE radio_stations SET name = ? WHERE id = ?", (name, station_id))
    if position is not None:
        order = _order(conn)
        order.remove(station_id)
        order.insert(min(position, len(order)), station_id)
        _number(conn, order)
    return _get(conn, station_id)


def remove(conn: sqlite3.Connection, station_id: int) -> None:
    """Take a station out of the list, and delete those that were taken out long ago."""
    _get(conn, station_id)
    now = int(time.time())
    conn.execute("DELETE FROM radio_stations WHERE removed_at < ?", (now - KEPT_SECONDS,))
    conn.execute("UPDATE radio_stations SET removed_at = ? WHERE id = ?", (now, station_id))
    _number(conn, _order(conn))


def restore(conn: sqlite3.Connection, station_id: int) -> StationRow:
    """Bring a removed station back to its place. One that is there stays as it is."""
    row = None
    if 0 < station_id <= _LARGEST_ID:
        row = conn.execute(
            "SELECT address, position, removed_at FROM radio_stations WHERE id = ?", (station_id,)
        ).fetchone()
    if row is None:
        raise _missing()
    if row["removed_at"] is not None:
        _check_room(conn, row["address"])
        order = _order(conn)
        order.insert(min(row["position"], len(order)), station_id)
        conn.execute("UPDATE radio_stations SET removed_at = NULL WHERE id = ?", (station_id,))
        _number(conn, order)
    return _get(conn, station_id)
