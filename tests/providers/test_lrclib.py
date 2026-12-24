import json
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

import httpx
import pytest

from fig.lyrics.lrc import timed_words
from fig.providers.base import Found, LyricsPayload, NotFound, Result, TrackQuery
from fig.providers.http import Limits
from fig.providers.lrclib import PROVIDER
from fig.providers.registry import load_providers
from tests.providers.fake import Recorded

DATA = Path(__file__).parent / "lrclib"
SYNCED = "[00:01.00]made up words\n[00:02.00]more of them"


def query(**changes: Any) -> TrackQuery:
    values = {
        "track_id": 1,
        "title": "Dusk Harbor",
        "artist": "Alex Band",
        "album": "First Light",
        "length_ms": 214_000,
    }
    return TrackQuery(**(values | changes))


def get_url(**changes: str) -> str:
    params = {
        "artist_name": "Alex Band",
        "track_name": "Dusk Harbor",
        "album_name": "First Light",
        "duration": "214",
    } | changes
    return "https://lrclib.net/api/get?" + urlencode({k: v for k, v in params.items() if v})


def search_url(title: str = "Dusk Harbor", artist: str = "Alex Band") -> str:
    params = {"artist_name": artist, "track_name": title}
    return "https://lrclib.net/api/search?" + urlencode(params)


def record(**changes: Any) -> dict[str, Any]:
    values: dict[str, Any] = {
        "trackName": "Dusk Harbor",
        "artistName": "Alex Band",
        "duration": 214.0,
        "instrumental": False,
        "plainLyrics": "made up words",
        "syncedLyrics": None,
    }
    return values | changes


def missed(recorded: Recorded, **changes: str) -> None:
    recorded.add(get_url(**changes), DATA / "miss.json", status=404)


def fetch(recorded: Recorded, q: TrackQuery | None = None) -> Result[LyricsPayload]:
    return PROVIDER.fetch(q or query(), recorded.http())


def searched(recorded: Recorded, *results: dict[str, Any]) -> Result[LyricsPayload]:
    missed(recorded)
    recorded.add(search_url(), list(results))
    return fetch(recorded)


def words(result: Result[LyricsPayload]) -> str:
    assert isinstance(result, Found)
    return result.value.plain


def test_it_is_registered() -> None:
    assert PROVIDER in load_providers()
    assert (PROVIDER.name, PROVIDER.kind) == ("lrclib", "lyrics")


def test_an_exact_match(recorded: Recorded) -> None:
    recorded.add(get_url(), DATA / "get.json")
    result = fetch(recorded)
    assert isinstance(result, Found)
    assert result.value.source == "lrclib"
    assert not result.value.instrumental
    assert result.value.plain.startswith("paper lanterns")
    assert timed_words(result.value.lrc or "") is not None
    assert len(recorded.requests) == 1


@pytest.mark.parametrize(
    ("length_ms", "seconds"), [(214_499, "214"), (214_500, "215"), (3_600_000, "3600")]
)
def test_the_length_is_in_whole_seconds(recorded: Recorded, length_ms: int, seconds: str) -> None:
    recorded.add(get_url(duration=seconds), record(duration=int(seconds)))
    assert isinstance(fetch(recorded, query(length_ms=length_ms)), Found)


def test_the_track_artist_is_asked_for(recorded: Recorded) -> None:
    recorded.add(get_url(), DATA / "get.json")
    assert isinstance(fetch(recorded, query(album_artist="Various", compilation=True)), Found)


def test_an_empty_album_is_left_out(recorded: Recorded) -> None:
    recorded.add(get_url(album_name=""), DATA / "get.json")
    assert isinstance(fetch(recorded, query(album=" ")), Found)


def test_search_after_a_404(recorded: Recorded) -> None:
    missed(recorded)
    recorded.add(search_url(), DATA / "search.json")
    result = fetch(recorded)
    assert words(result).startswith("paper lanterns")
    assert len(recorded.requests) == 2


@pytest.mark.parametrize(
    "changes",
    [{"trackName": "Another Song"}, {"artistName": "Sam"}, {"plainLyrics": None}, {"duration": 90}],
    ids=["title", "artist", "no-words", "length"],
)
def test_an_unfit_exact_answer_is_searched(recorded: Recorded, changes: dict[str, Any]) -> None:
    recorded.add(get_url(), record(**changes))
    recorded.add(search_url(), [record(plainLyrics="from the search")])
    assert words(fetch(recorded)) == "from the search"


@pytest.mark.parametrize(
    ("artist", "title"),
    [
        ("ALEX BAND", "dusk harbor"),
        ("Aléx Bänd", "Dusk, Harbor!"),
        ("Alex-Band", "Dusk Harbor (Remastered)"),
        ("Alex Band", "Dusk Harbor (Remastered 2011)"),
        ("Alex Band", "Dusk Harbor [2011 Remaster]"),
        ("Alex Band", "Dusk Harbor - 2011 Digital Remaster"),
        ("Alex Band", "Dusk Harbor - Remastered Version"),
    ],
)
def test_names_that_are_the_same(recorded: Recorded, artist: str, title: str) -> None:
    assert isinstance(searched(recorded, record(artistName=artist, trackName=title)), Found)


@pytest.mark.parametrize(
    "changes",
    [
        {"trackName": "Dusk Harbor (Live)"},
        {"trackName": "Dusk Harbor (Remix)"},
        {"trackName": "Dusk Harbor (Live, Remastered)"},
        {"trackName": "Dusk Harbor Remastered"},
        {"trackName": "Dusk Harbor (feat. Sam)"},
        {"artistName": "Alex Band feat. Sam"},
        {"artistName": "Alex Band, Alex Band"},
        {"artistName": None},
    ],
)
def test_names_that_differ(recorded: Recorded, changes: dict[str, Any]) -> None:
    assert searched(recorded, record(**changes)) == NotFound()


def test_a_remaster_tag_on_the_song(recorded: Recorded) -> None:
    title = "Dusk Harbor (Remastered 2011)"
    missed(recorded, track_name=title)
    recorded.add(search_url(), [record()])
    assert isinstance(fetch(recorded, query(title=title)), Found)


def test_marks_of_other_scripts_and_names_of_punctuation(recorded: Recorded) -> None:
    for wanted, other in [("か", "が"), ("की", "का"), ("!!!", "???")]:
        missed(recorded, artist_name=wanted)
        recorded.add(search_url(artist=wanted), [record(artistName=other)])
        assert fetch(recorded, query(artist=wanted)) == NotFound()


@pytest.mark.parametrize("duration", [204, 224, 224.4])
def test_within_ten_seconds(recorded: Recorded, duration: float) -> None:
    assert isinstance(searched(recorded, record(duration=duration)), Found)


@pytest.mark.parametrize("duration", [203, 225, None, "214", True])
def test_too_far_or_no_length(recorded: Recorded, duration: object) -> None:
    assert searched(recorded, record(duration=duration)) == NotFound()


def test_the_closest_comes_first(recorded: Recorded) -> None:
    result = searched(
        recorded,
        record(duration=219, syncedLyrics=SYNCED),
        record(duration=215, plainLyrics="closest"),
    )
    assert words(result) == "closest"


def test_synced_first_at_the_same_distance(recorded: Recorded) -> None:
    result = searched(
        recorded,
        record(duration=213),  # as close, and has no times
        record(duration=215, syncedLyrics="not timed", plainLyrics="unusable"),
        record(duration=215, syncedLyrics=SYNCED, plainLyrics="synced"),
    )
    assert words(result) == "synced"


def test_a_result_without_words_is_skipped(recorded: Recorded) -> None:
    result = searched(
        recorded,
        record(plainLyrics=None),
        record(plainLyrics="  ", syncedLyrics="[00:01.00]\n[00:02.00]"),
        record(duration=220, plainLyrics="has words"),
    )
    assert words(result) == "has words"


@pytest.mark.parametrize("from_search", [False, True])
def test_instrumental(recorded: Recorded, from_search: bool) -> None:
    body = json.loads((DATA / "instrumental.json").read_text())
    q = query(title="Tidal Theme", length_ms=266_000)
    if from_search:
        missed(recorded, track_name="Tidal Theme", duration="266")
        recorded.add(search_url(title="Tidal Theme"), [body])
    else:
        recorded.add(get_url(track_name="Tidal Theme", duration="266"), body)
    assert fetch(recorded, q) == Found(LyricsPayload("", None, True, "lrclib"))


def test_unusable_synced_lyrics_are_dropped(recorded: Recorded) -> None:
    recorded.add(get_url(), record(syncedLyrics="[00:01.00]one\nloose line"))
    assert fetch(recorded) == Found(LyricsPayload("made up words", None, False, "lrclib"))


@pytest.mark.parametrize(
    ("synced", "lrc"), [(SYNCED, SYNCED), ("[00:01.00]made up words\nmore of them", None)]
)
def test_words_from_synced_lyrics_alone(recorded: Recorded, synced: str, lrc: str | None) -> None:
    recorded.add(get_url(), record(plainLyrics=None, syncedLyrics=synced))
    expected = LyricsPayload("made up words\nmore of them", lrc, False, "lrclib")
    assert fetch(recorded) == Found(expected)


@pytest.mark.parametrize(
    "q", [query(artist=""), query(title=" "), query(artist=" ", title="")], ids=repr
)
def test_no_artist_or_title_makes_no_request(recorded: Recorded, q: TrackQuery) -> None:
    assert fetch(recorded, q) == NotFound()
    assert recorded.requests == []


@pytest.mark.parametrize("length_ms", [None, 0, 400])
def test_without_a_length_only_untimed_words(recorded: Recorded, length_ms: int | None) -> None:
    # The times and "no words" may belong to another cut of the song, so neither is taken.
    recorded.add(
        search_url(),
        [
            record(instrumental=True, plainLyrics=None),
            record(duration=500, plainLyrics=None, syncedLyrics=SYNCED),
        ],
    )
    result = fetch(recorded, query(length_ms=length_ms))
    assert result == Found(LyricsPayload("made up words\nmore of them", None, False, "lrclib"))


def test_without_a_length_nothing_for_an_instrumental(recorded: Recorded) -> None:
    recorded.add(search_url(), [record(instrumental=True, plainLyrics=None)])
    assert fetch(recorded, query(length_ms=None)) == NotFound()


def test_a_length_the_server_refuses_is_only_searched(recorded: Recorded) -> None:
    recorded.add(search_url(), [record(duration=4000, syncedLyrics=SYNCED)])
    result = fetch(recorded, query(length_ms=4_000_000))
    assert isinstance(result, Found) and result.value.lrc == SYNCED


@pytest.mark.parametrize(("path", "status"), [("get", 400), ("search", 404), ("search", 418)])
def test_an_unexpected_status_is_an_error(recorded: Recorded, path: str, status: int) -> None:
    if path == "get":
        recorded.add(get_url(), {}, status=status)
    else:
        missed(recorded)
        recorded.add(search_url(), {}, status=status)
    with pytest.raises(httpx.HTTPStatusError):
        fetch(recorded)


def test_a_search_answer_that_is_no_list_is_an_error(recorded: Recorded) -> None:
    missed(recorded)
    recorded.add(search_url(), {})
    with pytest.raises(ValueError, match="list"):
        fetch(recorded)


@pytest.mark.parametrize(
    "changes",
    [{"title": "Dawn"}, {"artist": "Sam"}, {"album": "Second"}, {"length_ms": 215_000},
     {"length_ms": None}],
    ids=repr,
)  # fmt: skip
def test_the_cache_key_covers_the_query(changes: dict[str, Any]) -> None:
    assert PROVIDER.cache_key(query(**changes)) != PROVIDER.cache_key(query())


def test_the_cache_key_ignores_what_is_not_sent() -> None:
    other = query(track_id=2, album_artist="Sam", year=2001, length_ms=214_200)
    assert PROVIDER.cache_key(other) == PROVIDER.cache_key(query())


def test_get_then_search_fit_in_the_wait(recorded: Recorded) -> None:
    waits: list[float] = []
    limits = Limits(clock=lambda: 0.0, sleep=waits.append)
    missed(recorded)
    recorded.add(search_url(), [record()])
    http = recorded.http(PROVIDER.name, PROVIDER.min_interval, limits)
    assert isinstance(PROVIDER.fetch(query(), http), Found)
    assert waits == [PROVIDER.min_interval]
    assert 0 < PROVIDER.min_interval <= 1
