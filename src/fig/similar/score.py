"""Pick songs that go with the starting songs. Arrays in, picks out.

Every song gets points against every starting song, and its three best matches count. So
a list with two moods gets songs for both, and none for the middle between them. The
points are worked out for a block of songs at a time, so that memory stays small: the
largest array has CHUNK rows and a column for each starting song.
"""

import math
from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

import numpy as np
import numpy.typing as npt

# --- Weights -----------------------------------------------------------------

# The points of a song against one starting song.
SIMILAR_ARTIST = 4.0  # times how similar the artists are, 0 to 1
SAME_ARTIST = 3.0
GENRE = 2.0  # times the rarity of the rarest shared genre, 0 to 1
YEARS = 1.0  # times exp(-difference / YEARS_APART)
YEARS_APART = 10.0
YEARS_UNKNOWN = 0.4
PLAYLIST = 2.0
SITTING = 2.0
MOODBAR = 0.5  # times exp(-distance / MOODBAR_APART)
MOODBAR_APART = 4.0
MOODBAR_UNKNOWN = 0.25

BEST_MATCHES = 3  # the starting songs that count for a song

# Added to the mean of the best matches. Taste is (rating - 5) / 5, or (score - 50) / 100.
PLAYED_LATELY = -2.0
FORGOTTEN = 0.5
SKIPPED = -1.5  # for each skipped song of the artist
SKIPPED_MOST = -3.0

FITS = 1.5  # a song with fewer points is not picked

# --- Rules -------------------------------------------------------------------

DISLIKED = 2  # half stars. A song with this rating or a lower one is never picked
LIKED = 7  # half stars, for FORGOTTEN
DAY = 86_400
YEAR = 365 * DAY
SITTING_SECONDS = 1800
SITTING_PLAYS = 2  # this many plays of a song near one of the starting song
POOL = 5  # times the count: how many of the best songs a pick is drawn from
ARTIST_SPAN = 15  # songs in a row, of which
ARTIST_MOST = 2  # this many may be by one artist
FEW_ARTISTS = 2  # starting songs by no more artists than this lift the limits for them

MOST_REASONS = 2
SAME_YEARS = 0.6  # "the same years" is a reason above this: about 5 years apart

CHUNK = 256  # songs that are compared at a time
_PLAYS_CHUNK = 8192
_TIE = np.float32(1e-4)  # points closer than this are equal
_LARGEST_ID = 2**63 - 1  # SQLite integers are 64 bit

type Ints = npt.NDArray[np.integer[Any]]
type Floats = npt.NDArray[np.float32]
type Bools = npt.NDArray[np.bool_]
type Kind = Literal["similarArtist", "sameArtist", "genre", "years", "playlist", "sitting"]
type Related = Mapping[str, Mapping[str, float]]


# --- What goes in and comes out ----------------------------------------------


@dataclass(frozen=True, slots=True, eq=False)
class Library:
    """The tags and moodbars of all tracks. It holds nothing about any listener.

    Each array has one entry for each track. A song's place in them is its position.
    """

    ids: Ints  # ascending
    missing: Bools
    song: Ints  # equal for tracks with the same artist and title
    artist: Ints  # a place in `artists`, 0 when unknown
    year: Ints  # 0 when unknown
    genre_set: Ints  # a place in `genre_sets`
    sound: Floats  # a row of standardized moodbar features each, 0 when unknown
    has_sound: Bools

    artists: Sequence[str]  # folded, "" first
    artist_places: Mapping[str, int]
    artist_names: Sequence[str]  # as they are tagged
    genre_sets: Sequence[tuple[int, ...]]  # places in `rarity`
    genre_names: Sequence[str]  # as they are tagged
    rarity: Floats

    def positions(self, ids: Collection[int]) -> Ints:
        """Where the known ones among `ids` are, in their order and with repeats."""
        wanted = np.array([i for i in ids if 0 < i <= _LARGEST_ID], dtype=np.int64)
        if not len(wanted) or not len(self.ids):
            return np.empty(0, dtype=np.int64)
        at = np.minimum(np.searchsorted(self.ids, wanted), len(self.ids) - 1)
        known: Ints = at[self.ids[at] == wanted]
        return known

    def artists_of(self, ids: Collection[int]) -> list[str]:
        """The folded names of the artists of `ids`, each once, without unknown ones."""
        found = dict.fromkeys(self.artist[self.positions(ids)].tolist())
        return [self.artists[place] for place in found if place]


@dataclass(frozen=True, slots=True, eq=False)
class Listener:
    """What one profile has done. The first three have an entry for each track."""

    rating: Floats  # half stars, NaN without one
    score: Floats  # 0 to 100, NaN without one
    last_played: Ints  # Unix seconds, 0 when never
    playlists: Sequence[Ints]  # the positions in each saved playlist
    play_song: Ints  # the position of each play
    play_at: Ints  # its Unix seconds, ascending


@dataclass(frozen=True, slots=True)
class Wanted:
    """Track ids, which may be unknown or repeated."""

    count: int
    seeds: Sequence[int]
    upcoming: Sequence[int] = ()  # the song playing and those after it, in order
    recent: Sequence[int] = ()  # what the list has added, oldest first
    skipped: Sequence[int] = ()


@dataclass(frozen=True, slots=True)
class Reason:
    kind: Kind
    name: str | None = None  # the starting artist, or the genre


@dataclass(frozen=True, slots=True)
class Picked:
    track_id: int
    reasons: tuple[Reason, ...]  # the strongest first


def rarity(songs_with_it: Ints, songs: int) -> Floats:
    """0 for a genre that every song has, and 1 for one that a single song has."""
    if songs < 2:
        return np.zeros(len(songs_with_it), dtype=np.float32)
    share = np.log(songs / np.maximum(songs_with_it, 1)) / math.log(songs)
    return np.clip(share, 0, 1).astype(np.float32)


# --- Points ------------------------------------------------------------------


class Matches:
    """The points of songs against each starting song, before they are added up."""

    def __init__(self, library: Library, listener: Listener, seeds: Ints, related: Related) -> None:
        self._library = library
        self._seeds = seeds
        self._seed_artist = library.artist[seeds]
        self._seed_year = library.year[seeds]
        self._similar_row, self._similar = self._similar_artists(related)
        self._genre_row, self._genre = self._shared_genres()
        self._members = self._playlists(listener.playlists)
        self._sitting = _sittings(listener, seeds, len(library.ids))

    def _similar_artists(self, related: Related) -> tuple[Ints, Floats]:
        """A row for each artist, and a table of rows by starting songs. Row 0 is 0."""
        library = self._library
        rows = np.zeros(len(library.artists), dtype=np.int32)
        table: list[Floats] = [np.zeros(len(self._seeds), dtype=np.float32)]
        for start in np.unique(self._seed_artist).tolist():
            columns = self._seed_artist == start
            for name, value in related.get(library.artists[start], {}).items():
                place = library.artist_places.get(name, 0)
                if place in (0, start):
                    continue
                if not rows[place]:
                    rows[place] = len(table)
                    table.append(np.zeros(len(self._seeds), dtype=np.float32))
                table[rows[place]][columns] = SIMILAR_ARTIST * value
        return rows, np.array(table)

    def _shared_genres(self) -> tuple[Ints, Floats]:
        """A row for each set of genres, and a table of rows by starting songs.

        Sets that differ only in genres that no starting song has share a row, so that the
        table stays small.
        """
        library = self._library
        seeds_with: dict[int, list[int]] = {}
        for column, place in enumerate(library.genre_set[self._seeds].tolist()):
            for genre in library.genre_sets[place]:
                seeds_with.setdefault(genre, []).append(column)
        row_of: dict[tuple[int, ...], int] = {}
        rows = np.empty(len(library.genre_sets), dtype=np.int32)
        for place, genres in enumerate(library.genre_sets):
            shared = tuple(genre for genre in genres if genre in seeds_with)
            rows[place] = row_of.setdefault(shared, len(row_of))
        rows_with: dict[int, list[int]] = {genre: [] for genre in seeds_with}
        for shared, row in row_of.items():
            for genre in shared:
                rows_with[genre].append(row)
        table = np.zeros((len(row_of), len(self._seeds)), dtype=np.float32)
        # The rarest last, so that it is the one that stays.
        for genre in sorted(seeds_with, key=lambda genre: float(library.rarity[genre])):
            table[np.ix_(rows_with[genre], seeds_with[genre])] = GENRE * library.rarity[genre]
        return rows, table

    def _playlists(self, playlists: Sequence[Ints]) -> npt.NDArray[np.uint8]:
        """Which songs are in which playlist, of those that hold a starting song."""
        started = np.zeros(len(self._library.ids), dtype=np.bool_)
        started[self._seeds] = True
        useful = [songs for songs in playlists if started[songs].any()]
        members = np.zeros((len(self._library.ids), len(useful)), dtype=np.uint8)
        for column, songs in enumerate(useful):
            members[songs, column] = 1
        return members

    def signals(self, songs: Ints) -> Iterator[tuple[Kind | None, Floats]]:
        """The points of each signal, by songs and starting songs. `songs` is ascending.

        One at a time, so that no more than one of them is in memory. None is for a
        signal that is no reason.
        """
        library, seeds = self._library, self._seeds
        yield "similarArtist", self._similar[self._similar_row[library.artist[songs]]]

        artist = library.artist[songs][:, None]
        same = (artist == self._seed_artist) & (artist != 0)
        yield "sameArtist", np.where(same, np.float32(SAME_ARTIST), np.float32(0))

        yield "genre", self._genre[self._genre_row[library.genre_set[songs]]]

        year = library.year[songs][:, None]
        apart = np.abs(year - self._seed_year).astype(np.float32)
        near = np.exp(apart / np.float32(-YEARS_APART)) * np.float32(YEARS)
        near[(year == 0) | (self._seed_year == 0)] = YEARS_UNKNOWN
        yield "years", near

        together = self._members[songs].astype(np.float32) @ self._members[seeds].T.astype(
            np.float32
        )
        yield "playlist", np.where(together > 0, np.float32(PLAYLIST), np.float32(0))

        played = np.zeros((len(songs), len(seeds)), dtype=np.float32)
        song, column = self._sitting
        at = np.searchsorted(songs, song)
        here = at < len(songs)
        here[here] = songs[at[here]] == song[here]
        played[at[here], column[here]] = SITTING
        yield "sitting", played

        sound, other = library.sound[songs], library.sound[seeds]
        squares = (sound**2).sum(axis=1)[:, None] + (other**2).sum(axis=1) - 2 * sound @ other.T
        distance = np.sqrt(np.maximum(squares, 0))
        alike = np.exp(distance / np.float32(-MOODBAR_APART)) * np.float32(MOODBAR)
        alike[~(library.has_sound[songs][:, None] & library.has_sound[seeds])] = MOODBAR_UNKNOWN
        yield None, alike

    def total(self, songs: Ints) -> Floats:
        total = np.zeros((len(songs), len(self._seeds)), dtype=np.float32)
        for _, points in self.signals(songs):
            total += points
        return total

    def best(self, songs: Ints, dice: np.random.Generator) -> tuple[Floats, Ints]:
        """For each of `songs`, the mean of its best matches, and the column of the best one.

        `songs` is ascending. Between equal matches the dice decide.
        """
        most = min(BEST_MATCHES, len(self._seeds))
        means = np.empty(len(songs), dtype=np.float32)
        homes = np.empty(len(songs), dtype=np.int64)
        # Cheaper than dice for every match, and as good: one number for each song, times a
        # large one for each column, leaves a rest that has nothing to do with either.
        by_column = 1000 + 1000 * dice.random(len(self._seeds), dtype=np.float32)
        for start in range(0, len(songs), CHUNK):
            part = slice(start, start + CHUNK)
            total = self.total(songs[part])
            by_song = dice.random((len(total), 1), dtype=np.float32)
            homes[part] = (total + _TIE * ((by_song * by_column) % 1)).argmax(axis=1)
            total.partition(len(self._seeds) - most, axis=1)
            means[part] = total[:, -most:].mean(axis=1)
        return means, homes

    def reasons(self, song: int) -> tuple[Reason, ...]:
        """What gave a song the most points in its best matches."""
        rows = np.array([song])
        best = np.argsort(-self.total(rows)[0], kind="stable")[:BEST_MATCHES]
        found: list[tuple[float, Reason]] = []
        for kind, points in self.signals(rows):
            match = points[0][best]
            mean = float(match.mean())
            if kind is None or mean <= (SAME_YEARS * YEARS if kind == "years" else 0):
                continue
            name = self._name(kind, song, int(best[match.argmax()]))
            found.append((mean, Reason(kind, name)))
        found.sort(key=lambda item: -item[0])
        return tuple(reason for _, reason in found[:MOST_REASONS])

    def _name(self, kind: Kind, song: int, column: int) -> str | None:
        library = self._library
        if kind in ("similarArtist", "sameArtist"):
            return library.artist_names[int(self._seed_artist[column])]
        if kind == "genre":
            theirs = library.genre_sets[int(library.genre_set[self._seeds[column]])]
            shared = set(theirs) & set(library.genre_sets[int(library.genre_set[song])])
            return library.genre_names[max(shared, key=lambda g: (float(library.rarity[g]), -g))]
        return None


def _sittings(listener: Listener, seeds: Ints, songs: int) -> tuple[Ints, Ints]:
    """Songs and starting songs that were played close together, SITTING_PLAYS times.

    The two arrays are positions and columns, and no pair is there twice.
    """
    column_of = np.full(songs, -1, dtype=np.int64)
    column_of[seeds] = np.arange(len(seeds))
    columns = column_of[listener.play_song]
    started = columns >= 0
    seed_at, seed_column = listener.play_at[started], columns[started]
    first = np.searchsorted(seed_at, listener.play_at - SITTING_SECONDS, side="left")
    last = np.searchsorted(seed_at, listener.play_at + SITTING_SECONDS, side="right")
    near = np.flatnonzero(last > first)
    keys: list[Ints] = [np.empty(0, dtype=np.int64)]
    for start in range(0, len(near), _PLAYS_CHUNK):
        plays = near[start : start + _PLAYS_CHUNK]
        sizes = last[plays] - first[plays]
        steps = np.arange(sizes.sum()) - np.repeat(np.cumsum(sizes) - sizes, sizes)
        places = np.repeat(first[plays], sizes) + steps
        # Once for each play of a song, however often the starting song was played near it.
        pairs = np.unique(
            np.repeat(np.arange(len(plays)), sizes) * len(seeds) + seed_column[places]
        )
        play, column = np.divmod(pairs, len(seeds))
        keys.append(listener.play_song[plays[play]] * len(seeds) + column)
    pairs, times = np.unique(np.concatenate(keys), return_counts=True)
    song, column = np.divmod(pairs[times >= SITTING_PLAYS], len(seeds))
    return song, column


def _extra(library: Library, listener: Listener, skipped: Ints, now: int) -> Floats:
    """The points of every song that do not depend on the starting songs."""
    taste = np.where(
        np.isnan(listener.rating), (listener.score - 50) / 100, (listener.rating - 5) / 5
    )
    skips = np.bincount(library.artist[np.unique(skipped)], minlength=len(library.artists))
    skips[0] = 0  # unknown artists are not one artist
    lowered = np.maximum(skips * SKIPPED, SKIPPED_MOST)
    # A liked song that was never played here counts as forgotten too.
    forgotten = (listener.rating >= LIKED) & (listener.last_played < now - YEAR)
    extra = np.nan_to_num(taste) + lowered[library.artist] + forgotten * FORGOTTEN
    return np.asarray(extra, dtype=np.float32)


def _held_back(listener: Listener, now: int) -> Floats:
    """PLAYED_LATELY for every song of the last day, and 0 for the others."""
    lately = (listener.last_played > 0) & (listener.last_played > now - DAY)
    return np.where(lately, np.float32(PLAYED_LATELY), np.float32(0))


# --- Picking -----------------------------------------------------------------


def pick(
    library: Library,
    listener: Listener,
    wanted: Wanted,
    *,
    related: Related,
    now: int,
    seed: int | None,
) -> list[Picked]:
    """Up to `wanted.count` songs to play after `wanted.upcoming`, in this order.

    `related` holds, for a folded artist name, the folded names of similar artists and how
    similar they are, from 0 to 1. `seed` fixes the dice, which are otherwise new each call.
    There are fewer songs, or none, when no more fit, and none without a known starting song.
    """
    seeds = np.unique(library.positions(wanted.seeds))
    if not len(seeds):
        return []
    upcoming = library.positions(wanted.upcoming)

    never = library.missing | (listener.rating <= DISLIKED)
    never[seeds] = never[upcoming] = True
    songs = np.flatnonzero(~_same_song(library, never))

    dice = np.random.default_rng(seed)
    matches = Matches(library, listener, seeds, related)
    points, homes = matches.best(songs, dice)
    points += _extra(library, listener, library.positions(wanted.skipped), now)[songs]
    held_back = _held_back(listener, now)[songs]

    added = library.positions(wanted.recent)
    recent = np.zeros(len(library.ids), dtype=np.bool_)
    recent[added] = True
    known = _same_song(library, recent)[songs]
    fresh = ~known & (points + held_back >= FITS)
    # Equal points in a new order each time, so that no song is always behind another.
    order = dice.permutation(np.flatnonzero(fresh))
    order = order[np.argsort(-(points + held_back)[order], kind="stable")]
    best = songs[order[_in_turns(homes[order], dice.random(len(seeds)))]]

    # The list itself has just played these, so that does not count against them. A song
    # that was added more than once counts from the last time.
    fits = np.zeros(len(library.ids), dtype=np.bool_)
    fits[songs[known & (points >= FITS)]] = True
    last = dict.fromkeys(reversed(added.tolist()))
    back = np.array([song for song in reversed(last) if fits[song]], dtype=np.int64)

    chosen = _draw(library, wanted.count, best, back, seeds, upcoming, dice)
    return [Picked(int(library.ids[song]), matches.reasons(song)) for song in chosen]


def _in_turns(homes: Ints, places: npt.NDArray[np.float64]) -> Ints:
    """An order in which every home has its first one, then every home its second, and so on.

    A home is the starting song that a song goes with best, and `places` gives the order of
    the homes. By points alone, the larger of two moods would take every place: with more
    starting songs, there are more artists with three of them, and more of the same year.
    """
    grouped = np.argsort(homes, kind="stable")
    sizes = np.unique(homes, return_counts=True)[1]
    turns = np.empty(len(homes), dtype=np.int64)
    turns[grouped] = np.arange(len(homes)) - np.repeat(np.cumsum(sizes) - sizes, sizes)
    return np.lexsort((places[homes], turns))


def _same_song(library: Library, chosen: Bools) -> Bools:
    """`chosen`, and every other track of the same songs."""
    songs = np.zeros(len(library.ids), dtype=np.bool_)
    songs[library.song[chosen]] = True
    every: Bools = songs[library.song]
    return every


def _draw(
    library: Library,
    count: int,
    best: Ints,
    back: Ints,
    seeds: Ints,
    upcoming: Ints,
    dice: np.random.Generator,
) -> list[int]:
    """Draw from the front of `best`, and take from `back` in order when it has nothing."""
    unlimited = {0}
    starting = set(library.artist[seeds].tolist())
    if len(starting) <= FEW_ARTISTS:
        unlimited |= starting
    before: list[int] = library.artist[upcoming].tolist()
    chosen: list[int] = []
    while len(chosen) < count:
        near = before[1 - ARTIST_SPAN :]
        full = {artist for artist in near if near.count(artist) >= ARTIST_MOST}
        full = (full | set(near[-1:])) - unlimited
        barred = np.zeros(len(library.artists), dtype=np.bool_)
        barred[list(full)] = True
        pool = best[~barred[library.artist[best]]][: POOL * count]
        if len(pool):
            # The chance falls evenly: n for the first, and 1 for the last.
            chances = np.arange(len(pool), 0, -1, dtype=np.float64)
            song = int(dice.choice(pool, p=chances / chances.sum()))
        else:
            pool = back[~barred[library.artist[back]]]
            if not len(pool):
                break
            song = int(pool[0])
        chosen.append(song)
        before.append(int(library.artist[song]))
        best = best[library.song[best] != library.song[song]]
        back = back[library.song[back] != library.song[song]]
    return chosen
