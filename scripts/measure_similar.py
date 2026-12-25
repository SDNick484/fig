#!/usr/bin/env python3
"""Measure how well each signal of similar songs does on a library.

Usage: python scripts/measure_similar.py copy-of-fig.db

The given file is only read: it is copied, with its -wal file if one lies beside it, into
a temporary folder that is removed at the end, and everything happens to the copy. No
request goes over the network. Similar artists come from what the database has cached.

The report goes to standard output and what is being done to standard error. Neither
holds a name from the library or how large it is, only shares and names of signals.
"""

import argparse
import shutil
import sqlite3
import sys
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import numpy as np
import numpy.typing as npt

from fig.db import Database, migrate
from fig.moodbar import store
from fig.similar.artists import related
from fig.similar.load import load_library, load_listener
from fig.similar.score import BEST_MATCHES, Library, Listener, Matches, Related
from fig.text import fold

SEED = 59
SONGS = 1000  # that are measured, or all that can be
FEWEST_SONGS = 50  # for a column to mean anything
BEST = 10
BATCH = 100  # songs whose best ten are worked out at a time

PLAYLISTS = 100  # that are measured at most
FEWEST_PLAYLISTS = 5  # for the measure to mean anything
FEWEST_ITEMS = 5  # different songs that a playlist needs
MOST_SEEDS = 200  # starting songs of one playlist
HIDDEN = 0.2
FIRST = 50
BLOCK = 2048  # songs that are compared with a playlist at a time

TIE = 1e-4  # as in score.py: points closer than this are equal

# In the order of Matches.signals.
SIGNALS = (
    "similar artists",
    "same artist",
    "genre",
    "years",
    "playlists",
    "same sitting",
    "moodbar",
)
MEASURES = ("same artist", "same writer", "same genre")

type Points = npt.NDArray[np.float32]
type Bools = npt.NDArray[np.bool_]
type Ints = npt.NDArray[np.int64]


class Unreadable(Exception):
    """The file is not a fig database. The message names no path."""


def say(text: str) -> None:
    print(text, file=sys.stderr, flush=True)


# --- The copy ----------------------------------------------------------------


@contextmanager
def private_copy(path: Path) -> Iterator[Database]:
    """A migrated copy of the database at `path`, with its moodbar features filled in.

    SQLite never opens `path`: opening a database in WAL mode, even read only, can leave
    files beside it. The bytes are copied instead.
    """
    with tempfile.TemporaryDirectory(prefix="fig-measure-") as folder:
        copy = Path(folder) / "fig.db"
        try:
            with path.open("rb") as given:
                if given.read(16) != b"SQLite format 3\x00":
                    raise Unreadable("this is not an SQLite database")
            say("Copying the database. The given file is only read.")
            shutil.copyfile(path, copy)
            wal = path.with_name(path.name + "-wal")
            if wal.is_file():
                shutil.copyfile(wal, copy.with_name(copy.name + "-wal"))
        except OSError as error:
            raise Unreadable(f"the file cannot be copied: {error.strerror}") from None
        try:
            with closing(sqlite3.connect(copy)) as conn:
                tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master")}
            if not {"tracks", "schema_migrations"} <= tables:
                raise Unreadable("this is not a fig database")
            db = Database(copy)
            say("Bringing the copy up to date.")
            migrate(db)
            say("Summing up the moodbars that have no numbers yet.")
            after = 0
            while (last := store.fill_features(db, after)) is not None:
                after = last
        except sqlite3.DatabaseError:
            raise Unreadable("the database is damaged, or the copy of it is not whole") from None
        yield db


# --- Points ------------------------------------------------------------------


def signals(matches: Matches, songs: Ints) -> list[Points]:
    """The points of each of SIGNALS, by songs and starting songs."""
    return [points for _, points in matches.signals(songs)]


def rows(points: list[Points], known: list[bool]) -> Iterator[tuple[str, Points]]:
    """Each signal alone, all of them, and all but one. Only those with any data."""
    total = np.zeros_like(points[0])
    for one in points:
        total += one
    for name, one, has in zip(SIGNALS, points, known, strict=True):
        if has:
            yield name, one
    yield "all", total
    for name, one, has in zip(SIGNALS, points, known, strict=True):
        if has:
            yield f"all without {name}", total - one


class Seen:
    """Which signals ever told one song from another."""

    def __init__(self) -> None:
        self._low = [np.inf] * len(SIGNALS)
        self._high = [-np.inf] * len(SIGNALS)

    def add(self, points: list[Points]) -> None:
        for place, one in enumerate(points):
            if one.size:
                self._low[place] = min(self._low[place], float(one.min()))
                self._high[place] = max(self._high[place], float(one.max()))

    def known(self) -> list[bool]:
        return [high > low for low, high in zip(self._low, self._high, strict=True)]


def best_of(points: Points, noise: Points, allowed: Bools, count: int) -> Ints:
    """For each column, the rows of its `count` best allowed points. The noise decides ties."""
    ranked = np.where(allowed, points + noise, -np.inf)
    count = min(count, len(ranked))
    found: Ints = np.argpartition(ranked, len(ranked) - count, axis=0)[-count:]
    return found


# --- One song, with its album hidden -----------------------------------------


@dataclass(frozen=True, slots=True, eq=False)
class Tags:
    """What the measures need beyond the Library. An entry for each track."""

    album: Ints  # equal for the tracks of one album, and -1 without an album tag
    writers: list[frozenset[str]]  # the composers, folded


def load_tags(conn: sqlite3.Connection) -> Tags:
    albums: dict[tuple[str, str], int] = {}
    album: list[int] = []
    writers: list[frozenset[str]] = []
    for row in conn.execute(
        "SELECT album, effective_album_artist, compilation_effective, composer"
        " FROM tracks ORDER BY id"
    ):
        title = fold(row["album"].strip()) or ""
        # The songs of a compilation have an artist each, and no album artist between them.
        by = "" if row["compilation_effective"] else fold(row["effective_album_artist"]) or ""
        album.append(albums.setdefault((title, by), len(albums)) if title else -1)
        names = (fold(name.strip()) for name in row["composer"].split(";"))
        writers.append(frozenset(name for name in names if name))
    return Tags(np.array(album, dtype=np.int64), writers)


def candidates_of(library: Library, tags: Tags, song: int) -> Bools:
    """What may be picked for one song: nothing of its album, and not the song again."""
    allowed: Bools = ~library.missing & (library.song != library.song[song])
    if tags.album[song] >= 0:
        allowed &= tags.album != tags.album[song]
    return allowed


class Truths:
    """For each measure, which tracks would count as a hit for one song.

    None for a song that the measure cannot judge.
    """

    def __init__(self, library: Library, tags: Tags) -> None:
        self._library = library
        self._tags = tags
        self._written: dict[str, list[int]] = {}
        for place, writers in enumerate(tags.writers):
            for name in writers:
                self._written.setdefault(name, []).append(place)
        sets_with: dict[int, list[int]] = {}
        for place, genres in enumerate(library.genre_sets):
            for genre in genres:
                sets_with.setdefault(genre, []).append(place)
        self._sets_with = sets_with

    def of(self, song: int, allowed: Bools) -> list[Bools | None]:
        library = self._library
        artist = int(library.artist[song])
        same = (library.artist == artist) & allowed if artist else None

        # A song that its artist wrote says no more than the artist does.
        writers = self._tags.writers[song]
        wrote = None
        if writers and library.artists[artist] not in writers:
            wrote = np.zeros(len(library.ids), dtype=np.bool_)
            for name in writers:
                wrote[self._written[name]] = True
            wrote &= allowed

        genres = library.genre_sets[int(library.genre_set[song])]
        shared = None
        if genres:
            sets = np.zeros(len(library.genre_sets), dtype=np.bool_)
            for genre in genres:
                sets[self._sets_with[genre]] = True
            shared = sets[library.genre_set] & allowed

        return [
            None if truth is None or not truth.any() else truth for truth in (same, wrote, shared)
        ]


@dataclass(frozen=True, slots=True)
class SongResults:
    """For each measured song: the share of its best ten that are hits, by row."""

    shares: dict[str, npt.NDArray[np.float64]]  # songs by measures, NaN when not judged
    chance: npt.NDArray[np.float64]  # songs by measures
    covered: Bools  # songs whose artist has similar artists
    known: list[bool]


def measure_songs(
    library: Library, listener: Listener, tags: Tags, near: Related, songs: Ints
) -> SongResults:
    truths = Truths(library, tags)
    every = np.arange(len(library.ids))
    dice = np.random.default_rng(SEED)
    shares: dict[str, npt.NDArray[np.float64]] = {}
    chance = np.full((len(songs), len(MEASURES)), np.nan)
    seen = Seen()
    batches = [songs[start : start + BATCH] for start in range(0, len(songs), BATCH)]
    # Which signals have data is known only after all songs, so every row is worked out.
    for number, batch in enumerate(batches):
        say(f"Songs with their album hidden: {100 * number // len(batches)}%")
        matches = Matches(library, listener, batch, near)
        points = signals(matches, every)
        seen.add(points)
        allowed = np.stack([candidates_of(library, tags, int(song)) for song in batch], axis=1)
        judged = [truths.of(int(song), allowed[:, column]) for column, song in enumerate(batch)]
        noise = TIE * dice.random(allowed.shape, dtype=np.float32)
        start = number * BATCH
        for column, three in enumerate(judged):
            for measure, truth in enumerate(three):
                if truth is not None:
                    chance[start + column, measure] = truth.sum() / allowed[:, column].sum()
        for name, table in rows(points, [True] * len(SIGNALS)):
            found = best_of(table, noise, allowed, BEST)
            out = shares.setdefault(name, np.full((len(songs), len(MEASURES)), np.nan))
            for column, three in enumerate(judged):
                for measure, truth in enumerate(three):
                    if truth is not None:
                        out[start + column, measure] = truth[found[:, column]].sum() / BEST
    covered = np.array([library.artists[library.artist[song]] in near for song in songs])
    return SongResults(shares, chance, covered, seen.known())


def measurable(library: Library, tags: Tags) -> Ints:
    """The songs whose artist has another song that is not on the same album."""
    here = np.flatnonzero(~library.missing & (library.artist != 0))
    of_artist: dict[int, set[tuple[int, int]]] = {}
    for place in here.tolist():
        of_artist.setdefault(int(library.artist[place]), set()).add(
            (int(tags.album[place]), int(library.song[place]))
        )
    found = [
        place
        for place in here.tolist()
        if any(
            song != library.song[place] and (tags.album[place] < 0 or album != tags.album[place])
            for album, song in of_artist[int(library.artist[place])]
        )
    ]
    return np.array(found, dtype=np.int64)


def sample(songs: Ints, most: int) -> Ints:
    """Up to `most` of `songs`, always the same ones, ascending."""
    if len(songs) <= most:
        return songs
    chosen: Ints = np.sort(np.random.default_rng(SEED).choice(songs, most, replace=False))
    return chosen


# --- Saved playlists, with a fifth of each hidden ----------------------------


@dataclass(frozen=True, slots=True, eq=False)
class Trial:
    listener: Listener  # without the hidden songs in this playlist
    seeds: Ints  # ascending
    candidates: Ints  # ascending
    hidden: Ints


def trials(library: Library, listeners: list[Listener]) -> list[Trial]:
    usable: list[tuple[Listener, int, Ints]] = []
    for listener in listeners:
        for number, items in enumerate(listener.playlists):
            here = items[~library.missing[items]]
            # One track of each song, so that a hidden one is not also a starting one.
            _, first = np.unique(library.song[here], return_index=True)
            if len(first) >= FEWEST_ITEMS:
                usable.append((listener, number, here[np.sort(first)]))
    dice = np.random.default_rng(SEED)
    if len(usable) > PLAYLISTS:
        usable = [usable[place] for place in np.sort(dice.choice(len(usable), PLAYLISTS, False))]
    made: list[Trial] = []
    for listener, number, songs in usable:
        order = dice.permutation(songs)
        cut = max(1, round(HIDDEN * len(songs)))
        hidden, visible = order[:cut], order[cut:]
        playlists = list(listener.playlists)
        items = playlists[number]
        playlists[number] = items[~np.isin(library.song[items], library.song[hidden])]
        # Evenly through a long list, as the browser takes its starting songs.
        visible = visible[
            np.linspace(0, len(visible) - 1, min(len(visible), MOST_SEEDS)).round().astype(int)
        ]
        free = ~library.missing & ~np.isin(library.song, library.song[order[cut:]])
        made.append(
            Trial(
                replace(listener, playlists=playlists),
                np.unique(visible),
                np.flatnonzero(free),
                hidden,
            )
        )
    return made


@dataclass(frozen=True, slots=True)
class PlaylistResults:
    shares: dict[str, float]  # of the hidden songs that came back, a mean over playlists
    chance: float
    known: list[bool]


def measure_playlists(library: Library, near: Related, made: list[Trial]) -> PlaylistResults:
    dice = np.random.default_rng(SEED)
    shares: dict[str, list[float]] = {}
    chance: list[float] = []
    seen = Seen()
    for number, trial in enumerate(made):
        say(f"Saved playlists with a fifth hidden: {100 * number // len(made)}%")
        matches = Matches(library, trial.listener, trial.seeds, near)
        most = min(BEST_MATCHES, len(trial.seeds))
        means: dict[str, list[Points]] = {}
        for start in range(0, len(trial.candidates), BLOCK):
            points = signals(matches, trial.candidates[start : start + BLOCK])
            seen.add(points)
            for name, table in rows(points, [True] * len(SIGNALS)):
                # The mean of a song's best matches, as in Matches.best.
                top = np.partition(table, table.shape[1] - most, axis=1)[:, -most:]
                means.setdefault(name, []).append(top.mean(axis=1))
        size = len(trial.candidates)
        noise = TIE * dice.random(size, dtype=np.float32)
        hidden = np.isin(trial.candidates, trial.hidden)
        could = max(1, min(int(hidden.sum()), FIRST))
        for name, parts in means.items():
            ranked = np.concatenate(parts) + noise
            found = np.argsort(-ranked, kind="stable")[:FIRST]
            shares.setdefault(name, []).append(float(hidden[found].sum()) / could)
        chance.append(float(hidden.sum()) * min(FIRST, size) / max(1, size) / could)
    return PlaylistResults(
        {name: float(np.mean(values)) for name, values in shares.items()},
        float(np.mean(chance)),
        seen.known(),
    )


# --- The report ---------------------------------------------------------------


def shown(name: str, known: list[bool]) -> bool:
    """Whether a row says anything: not one without the signal that it is about."""
    signal = name.removeprefix("all without ")
    return signal not in SIGNALS or known[SIGNALS.index(signal)]


def built_in(row: str, measure: str) -> bool:
    """Whether the row reads what the measure judges by."""
    signal = {"same artist": "same artist", "same genre": "genre"}.get(measure)
    if signal is None:
        return False
    return row in (signal, "all") or (
        row.startswith("all without ") and row != f"all without {signal}"
    )


def line(name: str, cells: list[str]) -> str:
    return f"{name:<28}" + "".join(f"{cell:>14}" for cell in cells)


def percent(value: float) -> str:
    return f"{100 * value:.1f}%"


def table_of_songs(results: SongResults, chosen: Bools) -> list[str]:
    judged = ~np.isnan(results.chance[chosen])
    enough = judged.sum(axis=0) >= FEWEST_SONGS

    def cells(name: str, values: npt.NDArray[np.float64]) -> list[str]:
        out = []
        for measure, title in enumerate(MEASURES):
            if not enough[measure]:
                out.append("too few")
                continue
            mark = "*" if built_in(name, title) else " "
            out.append(percent(float(values[judged[:, measure], measure].mean())) + mark)
        return out

    text = [line("", [f"{title} " for title in MEASURES])]
    for name, values in results.shares.items():
        if shown(name, results.known):
            text.append(line(name, cells(name, values[chosen])))
    text.append(line("chance", cells("chance", results.chance[chosen])))
    return text


def no_data(known: list[bool]) -> list[str]:
    missing = [name for name, has in zip(SIGNALS, known, strict=True) if not has]
    return [f"No data for this signal here, so it is left out: {name}." for name in missing]


def report_songs(results: SongResults) -> list[str]:
    text = [
        "## One song, with its album hidden",
        "",
        "Of the best ten songs, the share that is by the same artist, by the same writer, or",
        "of the same genre. A writer is a composer tag that does not name the song's artist,",
        "and no signal reads it. * marks a row that reads what its column judges by.",
        "The row 'same artist' is the most that the column 'same artist' can reach.",
        "'similar artists' never counts the artist itself, so that column says little for it.",
        "",
        "```",
        *table_of_songs(results, np.ones(len(results.covered), dtype=np.bool_)),
        "```",
        "",
        *no_data(results.known),
    ]
    judged = (~np.isnan(results.chance)).mean(axis=0)
    text.append(
        f"Of the measured songs, {judged[1]:.0%} have a writer to judge by,"
        f" and {judged[2]:.0%} a genre."
    )
    covered = float(results.covered.mean())
    text.append(f"Similar artists are cached for the artists of {covered:.0%} of them.")
    if 0 < covered < 1 and results.covered.sum() >= FEWEST_SONGS:
        text += [
            "",
            "### Only the songs whose artist has similar artists cached",
            "",
            "```",
            *table_of_songs(results, results.covered),
            "```",
        ]
    return text


def report_playlists(library: Library, near: Related, made: list[Trial]) -> list[str]:
    text = ["", "## Saved playlists, with a fifth of each hidden", ""]
    if len(made) < FEWEST_PLAYLISTS:
        return [
            *text,
            f"Not measured: fewer than {FEWEST_PLAYLISTS} saved playlists of"
            f" {FEWEST_ITEMS} songs or more, too few to mean anything.",
        ]
    results = measure_playlists(library, near, made)
    text += [
        f"Of the hidden songs, the share that is in the first {FIRST}. A playlist that hides",
        f"more than {FIRST} songs counts as whole when all {FIRST} are its hidden ones.",
        "",
        "```",
    ]
    text += [
        line(name, [percent(value)])
        for name, value in results.shares.items()
        if shown(name, results.known)
    ]
    text += [line("chance", [percent(results.chance)]), "```", "", *no_data(results.known)]
    return text


def measure(db: Database) -> str:
    say("Reading the library.")
    with db.read() as conn:
        library = load_library(conn)
        tags = load_tags(conn)
        profiles = [row["id"] for row in conn.execute("SELECT id FROM profiles ORDER BY id")]
        # Without a profile, as 0: nothing was listened to.
        listeners = [load_listener(conn, library, profile) for profile in profiles or [0]]
        songs = sample(measurable(library, tags), SONGS)
        made = trials(library, listeners)
        starting = [int(library.ids[place]) for place in songs]
        starting += [int(library.ids[place]) for trial in made for place in trial.seeds]
        say("Reading the cached similar artists. Nothing is asked over the network.")
        near = related(conn, library.artists_of(starting))

    text = ["# How well each signal picks similar songs", ""]
    if len(songs) < FEWEST_SONGS:
        text.append("Too few songs by an artist with a second album to measure single songs.")
    else:
        # What the listener did counts for single songs, so it is the one who did the most.
        listener = max(
            listeners,
            key=lambda one: len(one.play_song) + sum(len(items) for items in one.playlists),
        )
        text += report_songs(measure_songs(library, listener, tags, near, songs))
    text += report_playlists(library, near, made)
    say("Done.")
    return "\n".join(text)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    parser.add_argument("database", type=Path, help="a copy of fig.db. It is only read.")
    path = parser.parse_args(argv).database
    try:
        with private_copy(path) as db:
            print(measure(db))
    except Unreadable as error:
        say(f"Cannot measure: {error}.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
