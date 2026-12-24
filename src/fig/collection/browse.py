"""The collection tree: tracks grouped by up to three levels.

SQL picks the tracks that match, and the grouping and sorting happen here, so that the tree
and the list of ids come from the same code and agree on the order. One query serves any
depth, and each name is folded once however many tracks share it.
"""

import json
import re
import sqlite3
from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from functools import lru_cache

from fig.collection.filter_parser import parse_filter
from fig.collection.filter_sql import TRACKS_WITH_STATS, compile_filter
from fig.text import fold

VARIOUS_ARTISTS = "Various Artists"
UNKNOWN = "Unknown"
MOST_LEVELS = 3

_ARTIST_LEVELS = {"albumArtist", "artist"}
_ALBUM_LEVELS = {"album", "yearAlbum"}
# What names the column of a text level, and the column that may say how to sort it.
_TEXT_LEVELS = {
    "artist": ("artist", "artist_sort"),
    "genre": ("genre", None),
    "composer": ("composer", "composer_sort"),
}
GROUPS = {"albumArtist", "year", *_ALBUM_LEVELS, *_TEXT_LEVELS}

_COLUMNS = (
    "t.id, t.title, t.title_sort, t.artist, t.artist_sort, t.album, t.album_sort,"
    " t.album_artist, t.album_artist_sort, t.effective_album_artist, t.composer,"
    " t.composer_sort, t.genre, t.effective_original_year AS year, t.compilation_effective,"
    " t.track_no, t.disc_no"
)
_ARTICLE = re.compile(r"(?:the|an|a)\s+(?=\S)", re.IGNORECASE)

# Where a name or a node goes: its divider's place, and then what it is sorted by.
Order = tuple[object, ...]


@dataclass(frozen=True)
class Node:
    key: str
    label: str
    divider: str
    order: Order
    rows: list[sqlite3.Row]
    is_album: bool

    def cover_track_id(self) -> int | None:
        """An album's first track. Asked for only where it is shown."""
        return min(self.rows, key=_track_order)["id"] if self.is_album else None


def _without_article(name: str) -> str:
    name = name.strip()
    article = _ARTICLE.match(name)
    return name[article.end() :] if article else name


@lru_cache(maxsize=65536)
def _identity(name: str) -> str:
    """Equal for names that are one group. "" is an unknown name."""
    return fold(_without_article(name)) or ""


def _album_artist_id(row: sqlite3.Row) -> str | None:
    """The group of the album's artist. None is Various Artists as a group.

    An album artist tag that says Various Artists means that group. A track whose artist
    is called that, with no album artist tag, is by an artist of that name.
    """
    tag = _identity(row["album_artist"])
    if tag == fold(VARIOUS_ARTISTS) or (not tag and row["compilation_effective"]):
        return None
    return _identity(row["effective_album_artist"])


def _identify(level: str) -> Callable[[sqlite3.Row], tuple[object, ...]]:
    """What makes two tracks one node at this level."""
    if level == "albumArtist":
        return lambda row: (_album_artist_id(row),)
    if level == "album":
        return lambda row: (_identity(row["album"]), _album_artist_id(row))
    if level == "yearAlbum":
        return lambda row: (row["year"], _identity(row["album"]), _album_artist_id(row))
    if level == "year":
        return lambda row: (row["year"],)
    column = _TEXT_LEVELS[level][0]
    return lambda row: (_identity(row[column]),)


def _most_common(values: Counter[str]) -> str:
    return min(values.items(), key=lambda item: (-item[1], item[0]))[0] if values else ""


def _name(names: Counter[str], sort_tags: Counter[str]) -> tuple[str, str, Order]:
    """The spelling to show, its divider, and where it goes."""
    label = _most_common(names)
    by = (fold(_most_common(sort_tags).strip() or _without_article(label)) or "").strip()
    first = by[:1]
    if first.isalpha():
        return label, first.upper(), (2, by)
    if first.isdecimal():
        return label, "0-9", (1, by)
    return label, "#", (0, by)


def _count(rows: list[sqlite3.Row], column: str | None) -> Counter[str]:
    if column is None:
        return Counter()
    return Counter(value for row in rows if (value := row[column].strip()))


def _album_artist_name(rows: list[sqlite3.Row]) -> tuple[str, str, Order]:
    if _album_artist_id(rows[0]) is None:
        return _name(Counter([VARIOUS_ARTISTS]), Counter())
    # The sort tag that goes with the name that was taken.
    tags = Counter(
        tag
        for row in rows
        if (tag := row["album_artist_sort" if row["album_artist"] else "artist_sort"].strip())
    )
    return _name(_count(rows, "effective_album_artist"), tags)


def _track_order(row: sqlite3.Row) -> Order:
    title = row["title_sort"] or _without_article(row["title"])
    return (
        1 if row["disc_no"] is None else row["disc_no"],
        row["track_no"] is None,  # after the numbered ones
        row["track_no"] or 0,
        fold(title),
        row["id"],
    )


def _node(level: str, key: str, rows: list[sqlite3.Row], *, below_artist: bool) -> Node:
    if level == "year":
        year = rows[0]["year"]
        label = UNKNOWN if year is None else str(year)
        divider = "#" if year is None else "0-9"
        order: Order = (year is not None, year or 0)
    elif level in _ALBUM_LEVELS:
        label, divider, order = _name(_count(rows, "album"), _count(rows, "album_sort"))
        label = label or UNKNOWN
        order = (order, _album_artist_name(rows)[2])
        if level == "yearAlbum" or below_artist:
            years = Counter(row["year"] for row in rows if row["year"] is not None)
            year = min(years, key=lambda y: (-years[y], y)) if years else None
            divider = "#" if year is None else "0-9"
            order = (year is not None, year or 0, *order)
            if level == "yearAlbum" and year is not None:
                label = f"{year} - {label}"
    else:
        if level == "albumArtist":
            label, divider, order = _album_artist_name(rows)
        else:
            column, sort_column = _TEXT_LEVELS[level]
            label, divider, order = _name(_count(rows, column), _count(rows, sort_column))
        label = label or UNKNOWN
    return Node(key, label, divider, (*order, key), rows, level in _ALBUM_LEVELS)


def _encode(identity: tuple[object, ...]) -> str:
    return json.dumps(identity, ensure_ascii=False, separators=(",", ":"))


def _split(level: str, rows: Sequence[sqlite3.Row]) -> dict[tuple[object, ...], list[sqlite3.Row]]:
    identify = _identify(level)
    groups: dict[tuple[object, ...], list[sqlite3.Row]] = {}
    for row in rows:
        groups.setdefault(identify(row), []).append(row)
    return groups


def _nodes(level: str, rows: Sequence[sqlite3.Row], *, below_artist: bool) -> list[Node]:
    found = [
        _node(level, _encode(identity), group, below_artist=below_artist)
        for identity, group in _split(level, rows).items()
    ]
    return sorted(found, key=lambda node: node.order)


def _select(
    conn: sqlite3.Connection,
    group: Sequence[str],
    path: Sequence[str],
    filter_text: str,
    profile_id: int,
) -> list[sqlite3.Row]:
    """The tracks that match the filter and are under the path."""
    where, params = compile_filter(parse_filter(filter_text), profile_id)
    rows = conn.execute(
        f"SELECT {_COLUMNS} {TRACKS_WITH_STATS}"
        # "+" keeps SQLite from choosing that column's index, which reads nearly every row.
        f" WHERE +t.missing_since IS NULL AND ({where})",
        [profile_id, *params],
    ).fetchall()
    for level, key in zip(group, path, strict=False):
        groups = _split(level, rows)
        rows = next((found for name, found in groups.items() if _encode(name) == key), [])
    return rows


def browse(
    conn: sqlite3.Connection,
    group: Sequence[str],
    path: Sequence[str],
    filter_text: str,
    profile_id: int,
) -> list[Node]:
    """The nodes under a path that is shorter than the group."""
    rows = _select(conn, group, path, filter_text, profile_id)
    below_artist = bool(_ARTIST_LEVELS.intersection(group[: len(path)]))
    return _nodes(group[len(path)], rows, below_artist=below_artist)


def track_ids(
    conn: sqlite3.Connection,
    group: Sequence[str],
    path: Sequence[str],
    filter_text: str,
    profile_id: int,
) -> list[int]:
    """Every track under the path, in the order the fully opened tree shows them.

    Where the group has no album level, the tracks at the bottom are listed album artist by
    album artist and album by album, so that disc and track numbers do not interleave.
    """
    levels = list(group[len(path) :])
    if not _ALBUM_LEVELS.intersection(group):
        levels += [level for level in ("albumArtist", "album") if level not in group]
    ids: list[int] = []

    def walk(rows: list[sqlite3.Row], depth: int, below_artist: bool) -> None:
        if depth == len(levels):
            ids.extend(row["id"] for row in sorted(rows, key=_track_order))
            return
        level = levels[depth]
        for node in _nodes(level, rows, below_artist=below_artist):
            walk(node.rows, depth + 1, below_artist or level in _ARTIST_LEVELS)

    below_artist = bool(_ARTIST_LEVELS.intersection(group[: len(path)]))
    walk(_select(conn, group, path, filter_text, profile_id), 0, below_artist)
    return ids
