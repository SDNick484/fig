"""The Cover Art Archive provider, its job, and the route that asks for the job.

data/release_group_search.json is a real MusicBrainz answer, trimmed. The redirects
are those of the archive, and every image is generated.
"""

import json
from contextlib import closing
from dataclasses import replace
from functools import partial
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.covers import fetch_job
from fig.covers.local import cover_for
from fig.covers.store import CoverStore
from fig.db import Database
from fig.jobs.queue import JobQueue
from fig.jobs.registry import load_handlers
from fig.jobs.worker import JobContext, RetryLater
from fig.providers.base import Found, NotFound, TrackQuery
from fig.providers.cover_art_archive import PROVIDER, SOURCE
from fig.providers.http import Limits
from fig.providers.registry import load_providers
from fig.providers.service import ProviderService, Shared
from tests.covers.images import BLUE, picture
from tests.factories import make_track
from tests.providers.fake import Recorded

SEARCH = Path(__file__).parent / "data" / "release_group_search.json"
RELEASE = "11111111-1111-4111-8111-111111111111"
GROUP = "1b022e01-4da6-387b-8658-8678046e4cef"  # the album in the recorded search
CAA = "https://coverartarchive.org"
MB = "https://musicbrainz.org/ws/2/release-group/"
FRONT_RELEASE = f"{CAA}/release/{RELEASE}/front-1200"
FRONT_GROUP = f"{CAA}/release-group/{GROUP}/front-1200"
IMAGE = picture(BLUE, size=(120, 120), format="JPEG")


def search_url(album: str, artist: str) -> str:
    query = f'releasegroup:"{album}" AND artist:"{artist}"'
    return str(httpx.URL(MB, params={"query": query, "fmt": "json", "limit": 100}))


def query(**given: Any) -> TrackQuery:
    return TrackQuery(track_id=1, **{"album": "Nevermind", "artist": "Nirvana", **given})


def group(id: str, title: str, *artists: str, kind: str = "Album", **more: Any) -> dict[str, Any]:
    credit = [{"name": name, "artist": {"name": name}} for name in artists]
    for part in credit[:-1]:
        part["joinphrase"] = " & "
    return {"id": id, "title": title, "primary-type": kind, "artist-credit": credit, **more}


def fetch(recorded: Recorded, q: TrackQuery) -> object:
    limits = Limits(sleep=lambda _: None)
    return PROVIDER.fetch(q, recorded.http(PROVIDER.name, PROVIDER.min_interval, limits))


def test_the_release_comes_first_and_redirects_are_followed(recorded: Recorded) -> None:
    item = "mbid-x/mbid-x-1_thumb1200.jpg"
    recorded.add(
        FRONT_RELEASE,
        status=307,
        headers={"location": f"https://archive.org/download/{item}"},
    )
    node = f"https://dn000.ca.archive.org/0/items/{item}"
    recorded.add(f"https://archive.org/download/{item}", status=302, headers={"location": node})
    recorded.add(node, IMAGE)
    result = fetch(recorded, query(mb_release_id=RELEASE, mb_release_group_id=GROUP))
    assert isinstance(result, Found)
    assert (result.value.data, result.value.source) == (IMAGE, SOURCE)
    assert recorded.urls[-1] == node


def test_then_the_release_group(recorded: Recorded) -> None:
    recorded.add(FRONT_RELEASE, status=404)
    recorded.add(FRONT_GROUP, IMAGE)
    result = fetch(recorded, query(mb_release_id=RELEASE, mb_release_group_id=GROUP))
    assert isinstance(result, Found)
    assert recorded.urls == [FRONT_RELEASE, FRONT_GROUP]


def test_with_ids_there_is_no_search(recorded: Recorded) -> None:
    recorded.add(FRONT_RELEASE, status=404)
    assert fetch(recorded, query(mb_release_id=RELEASE)) == NotFound()


def test_without_ids_the_search_must_match(recorded: Recorded) -> None:
    # Also a broken tag, which is no ID. The other eight results are near misses.
    recorded.add(search_url("nevermind", "NIRVANA"), SEARCH)
    recorded.add(FRONT_GROUP, IMAGE)
    result = fetch(recorded, query(album="nevermind", artist="NIRVANA", mb_release_id="../x"))
    assert isinstance(result, Found)
    assert [r.url.path for r in recorded.requests][-1] == f"/release-group/{GROUP}/front-1200"


@pytest.mark.parametrize(
    "groups",
    [
        [],
        [group(GROUP, "Nevermind Sessions", "Nirvana")],
        [group(GROUP, "Nevermind", "Nirvana UK")],
        [group(GROUP, "Nevermind", "Nirvana", "Alex")],
        [group(GROUP, "Nevermind", "Nirvana"), group(RELEASE, "Nevermind", "Nirvana")],
        [
            group(GROUP, "Nevermind", "Nirvana", kind="Single"),
            group(RELEASE, "Nevermind", "Nirvana", kind="EP"),
        ],
    ],
)
def test_no_cover_rather_than_a_wrong_one(recorded: Recorded, groups: list[Any]) -> None:
    recorded.add(search_url("Nevermind", "Nirvana"), {"release-groups": groups})
    assert fetch(recorded, query()) == NotFound()


def test_the_album_beats_the_single_of_its_name(recorded: Recorded) -> None:
    groups = [
        group(RELEASE, "Nevermind", "Nirvana", kind="Single"),
        group(GROUP, "Nevermind", "Nirvana"),
    ]
    recorded.add(search_url("Nevermind", "Nirvana"), {"release-groups": groups})
    recorded.add(FRONT_GROUP, IMAGE)
    assert isinstance(fetch(recorded, query()), Found)


def test_matching_ignores_case_accents_and_typography(recorded: Recorded) -> None:
    groups = [group(GROUP, "Alex\u2019s  Caf\u00e9\u2010Songs", "Alex", "Sam")]
    recorded.add(search_url("alex's cafe-songs", "Alex & Sam"), {"release-groups": groups})
    recorded.add(FRONT_GROUP, IMAGE)
    q = query(album="alex's cafe-songs", artist="Alex & Sam")
    assert isinstance(fetch(recorded, q), Found)


def test_the_artist_searched_for_is_the_one_the_album_is_grouped_by(recorded: Recorded) -> None:
    for artist in ("Various Artists", "Jordan"):
        recorded.add(search_url("Mix", artist), {"release-groups": []})
    fetch(recorded, query(album="Mix", artist="Alex", compilation=True))
    fetch(recorded, query(album="Mix", artist="Alex", album_artist="Jordan", compilation=True))
    assert len(recorded.requests) == 2


def test_quotes_and_backslashes_stay_inside_the_phrase(recorded: Recorded) -> None:
    recorded.add(search_url('a \\"b\\" \\\\', "Sam"), {"release-groups": []})
    assert fetch(recorded, query(album='a "b" \\', artist="Sam")) == NotFound()


@pytest.mark.parametrize("empty", [{"album": ""}, {"artist": ""}, {"album": "  "}])
def test_an_empty_album_or_artist_makes_no_request(
    recorded: Recorded, empty: dict[str, str]
) -> None:
    assert fetch(recorded, query(mb_release_id=RELEASE, **empty)) == NotFound()
    assert recorded.requests == []


def test_both_are_registered() -> None:
    assert PROVIDER in load_providers()
    assert load_handlers()["cover"] is fetch_job.run


# The job.


@pytest.fixture
def online(settings: Settings) -> Settings:
    return replace(settings, providers_enabled=True)


@pytest.fixture
def network(recorded: Recorded, monkeypatch: pytest.MonkeyPatch) -> Recorded:
    """The job's requests go to the recorded answers."""
    shared = Shared(Limits(sleep=lambda _: None))
    service = partial(ProviderService, transport=recorded, resolve=recorded.resolve, shared=shared)
    monkeypatch.setattr(fetch_job, "ProviderService", service)
    return recorded


def add_track(settings: Settings, db: Database, path: str, **columns: object) -> int:
    file = settings.music_dir / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"audio")
    with db.write() as conn:
        return make_track(conn, path=path, **{"album": "Nevermind", "artist": "Nirvana", **columns})


def covers(db: Database) -> dict[int, str]:
    with db.read() as conn:
        rows = conn.execute("SELECT track_id, source FROM covers WHERE hash IS NOT NULL")
        return {row["track_id"]: row["source"] for row in rows}


KEY = json.dumps(["Nevermind", "Nirvana"])


def run(db: Database, settings: Settings, key: str = KEY) -> None:
    fetch_job.run(JobContext(db, settings), key)


def test_the_job_covers_the_whole_album(online: Settings, db: Database, network: Recorded) -> None:
    own = add_track(online, db, "own/1.flac")
    (online.music_dir / "own/cover.png").write_bytes(picture())
    first = add_track(online, db, "a/1.flac", track_no=1)
    second = add_track(online, db, "a/2.flac", track_no=2, mb_release_id=RELEASE)
    other = add_track(online, db, "b/1.flac", artist="Alex")
    gone = add_track(online, db, "c/1.flac", missing_since=1)
    network.add(FRONT_RELEASE, IMAGE)
    run(db, online)
    assert covers(db) == {own: "folder", first: SOURCE, second: SOURCE}
    assert other not in covers(db) and gone not in covers(db)
    assert len(network.requests) == 1
    run(db, online)  # nothing is lacking, so nothing is asked
    assert len(network.requests) == 1


def test_a_folder_image_added_later_wins(online: Settings, db: Database, network: Recorded) -> None:
    track = add_track(online, db, "a/1.flac", mb_release_id=RELEASE)
    network.add(FRONT_RELEASE, IMAGE)
    run(db, online)
    (online.music_dir / "a/cover.png").write_bytes(picture())
    store = CoverStore(online.data_dir / "covers", online.music_dir)
    with closing(db.connect()) as conn:
        cover_for(conn, store, track)
    assert covers(db) == {track: "folder"}


def test_a_compilation_is_one_album(online: Settings, db: Database, network: Recorded) -> None:
    tracks = [
        add_track(online, db, f"mix/{n}.flac", album="Mix", artist=n, compilation_detected=True)
        for n in ("Alex", "Sam")
    ]
    network.add(
        search_url("Mix", "Various Artists"),
        {"release-groups": [group(GROUP, "Mix", "Various Artists")]},
    )
    network.add(FRONT_GROUP, IMAGE)
    run(db, online, json.dumps(["Mix", "Various Artists"]))
    assert set(covers(db)) == set(tracks)


@pytest.mark.parametrize("body", [b"", b"not an image"])
def test_nothing_usable_is_remembered(
    online: Settings, db: Database, network: Recorded, body: bytes
) -> None:
    track = add_track(online, db, "a/1.flac", mb_release_id=RELEASE)
    network.add(FRONT_RELEASE, body, status=200 if body else 404)
    run(db, online)
    assert covers(db) == {}
    with closing(db.connect()) as conn:
        fetch_job.want_cover(JobQueue(db), db, conn, track)
    assert JobQueue(db).get("cover", KEY) is None


@pytest.mark.parametrize(("asked", "waits"), [("7", 3600), ("7200", 7200)])
def test_try_later_becomes_retry_later_in_an_hour_or_more(
    online: Settings, db: Database, network: Recorded, asked: str, waits: int
) -> None:
    add_track(online, db, "a/1.flac", mb_release_id=RELEASE)
    network.add(FRONT_RELEASE, status=503, headers={"retry-after": asked})
    with pytest.raises(RetryLater) as later:
        run(db, online)
    assert later.value.seconds == waits


def test_a_job_run_with_providers_off_concludes_nothing(
    settings: Settings, db: Database, network: Recorded
) -> None:
    track = add_track(settings, db, "a/1.flac")
    run(db, settings)
    with closing(db.connect()) as conn:
        fetch_job.want_cover(JobQueue(db), db, conn, track)
    assert JobQueue(db).get("cover", KEY) is not None
    assert network.requests == []


# The route.


def ask(settings: Settings, track: int, times: int = 1) -> None:
    with TestClient(create_app(settings)) as client:
        for _ in range(times):
            response = client.get(f"/api/covers/{track}?size=64")
            assert response.status_code == 404
            assert response.headers["cache-control"] == "no-store"


def queued(db: Database) -> list[tuple[str, str, int]]:
    with db.read() as conn:
        rows = conn.execute("SELECT key, state, again FROM jobs ORDER BY id")
        return [(row["key"], row["state"], row["again"]) for row in rows]


def test_one_job_for_an_album_however_often_asked(online: Settings, db: Database) -> None:
    first = add_track(online, db, "a/1.flac")
    second = add_track(online, db, "a/2.flac")
    ask(online, first, 3)
    ask(online, second)
    assert queued(db) == [(KEY, "queued", 0)]
    assert JobQueue(db).claim() is not None
    ask(online, first)  # adding a running job would run it again
    assert queued(db) == [(KEY, "running", 0)]


def test_a_failed_job_stays_failed(online: Settings, db: Database) -> None:
    track = add_track(online, db, "a/1.flac")
    ask(online, track)
    queue = JobQueue(db, retry_delays=())
    job = queue.claim()
    assert job is not None
    queue.fail(job.id, job.run, "broken")
    ask(online, track)
    assert queued(db) == [(KEY, "failed", 0)]


def test_any_characters_make_a_key(online: Settings, db: Database) -> None:
    album, artist = 'a "b" ],[ \\ \n \u00e9 \U0001f3b5', "x\x00y"
    ask(online, add_track(online, db, "a/1.flac", album=album, artist=artist))
    assert [json.loads(key) for key, _, _ in queued(db)] == [[album, artist]]


@pytest.mark.parametrize("columns", [{"album": ""}, {"artist": ""}, {"missing_since": 1}])
def test_no_job(online: Settings, db: Database, columns: dict[str, object]) -> None:
    ask(online, add_track(online, db, "a/1.flac", **columns))
    assert queued(db) == []


def test_no_job_with_providers_off(settings: Settings, db: Database) -> None:
    ask(settings, add_track(settings, db, "a/1.flac"))
    assert queued(db) == []
