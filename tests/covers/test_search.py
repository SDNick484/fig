"""The search for covers to choose from, their images, and choosing one.

The search answers are the recorded one, or of the same shape. Every image is generated.
"""

import asyncio
import logging
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from fig.app import create_app
from fig.config import Settings
from fig.covers import search as cover_search
from fig.covers.search import AT_ONCE, CoverSearch
from fig.db import Database
from fig.providers.http import Limits
from fig.providers.service import ProviderService, Shared
from tests.covers.images import BLUE, picture
from tests.factories import make_track
from tests.providers.fake import Recorded

SEARCH = Path(__file__).parents[1] / "providers" / "data" / "release_group_search.json"
MB = "https://musicbrainz.org/ws/2/release-group/"
CAA = "https://coverartarchive.org/release-group"
GROUP = "1b022e01-4da6-387b-8658-8678046e4cef"  # the album in the recorded search
IMAGE = picture(BLUE, size=(120, 120), format="JPEG")
NEVERMIND = (
    '(artist:"Nirvana" AND (releasegroup:"Nevermind"))'
    ' OR releasegroup:"Nevermind" OR artist:"Nevermind"'
    ' OR releasegroup:"Nirvana" OR artist:"Nirvana"'
)


def search_url(query: str) -> str:
    return str(httpx.URL(MB, params={"query": query, "fmt": "json", "limit": 100}))


def words(*given: str) -> str:
    return " OR ".join(f'releasegroup:"{word}" OR artist:"{word}"' for word in given)


def mbid(number: int) -> str:
    return f"00000000-0000-4000-8000-{number:012}"


def group(number: int, title: str, artist: str = "Nirvana", **more: Any) -> dict[str, Any]:
    credit = [{"name": artist, "artist": {"name": artist}}]
    return {"id": mbid(number), "title": title, "artist-credit": credit, **more}


class Clock:
    def __init__(self) -> None:
        self.time = 1000.0

    def __call__(self) -> float:
        return self.time


@pytest.fixture
def recorded() -> Iterator[Recorded]:
    fake = Recorded()
    yield fake
    assert fake.unexpected == []


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def online(settings: Settings, recorded: Recorded, clock: Clock) -> Iterator[TestClient]:
    app = create_app(replace(settings, providers_enabled=True))
    providers = ProviderService(
        app.state.db,
        app.state.settings,
        transport=recorded,
        resolve=recorded.resolve,
        shared=Shared(Limits(sleep=lambda _: None)),
    )
    app.state.cover_search = CoverSearch(providers, clock)
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        yield client


def album(db: Database, **columns: object) -> int:
    with db.write() as conn:
        return make_track(conn, **{"album": "Nevermind", "artist": "Nirvana", **columns})


def ask(client: TestClient, track: int, q: str | None = None) -> dict[str, Any]:
    response = client.get(
        f"/api/albums/{track}/cover-candidates", params={} if q is None else {"q": q}
    )
    assert response.status_code == 200, response.text
    answer: dict[str, Any] = response.json()
    return answer


def titles(answer: dict[str, Any]) -> list[str]:
    assert answer["status"] == "ok"
    return [candidate["title"] for candidate in answer["candidates"]]


# The search.


def test_without_words_it_searches_for_the_album_and_its_artist(
    online: TestClient, db: Database, recorded: Recorded
) -> None:
    track = album(db)
    recorded.add(search_url(NEVERMIND), SEARCH)
    answer = ask(online, track)
    assert answer["query"] == "Nevermind Nirvana"
    assert answer["candidates"][0] == {
        "id": GROUP,
        "title": "Nevermind",
        "artist": "Nirvana",
        "year": 1991,
    }
    assert answer["candidates"][1]["year"] is None
    assert len(titles(answer)) == 9
    # The same words typed, or none, are the same search, and it is not made again.
    assert ask(online, track, " Nevermind Nirvana ") == answer
    assert ask(online, track, " ") == answer
    assert len(recorded.requests) == 1


def test_an_answer_is_kept_for_a_while(
    online: TestClient, db: Database, recorded: Recorded, clock: Clock
) -> None:
    track = album(db)
    recorded.add(search_url(NEVERMIND), SEARCH)
    ask(online, track)
    clock.time += cover_search.SEARCH_SECONDS
    ask(online, track)
    assert len(recorded.requests) == 2


def test_the_best_match_is_first_and_each_group_is_there_once(
    online: TestClient, db: Database, recorded: Recorded
) -> None:
    track = album(db)
    groups = [
        group(1, "Nevermind", "Alex"),
        group(2, "Unrelated", "Sam"),
        group(3, "Bleach"),
        group(4, "Nevermind Sessions"),
        group(5, "NEVERMIND"),
        group(5, "Nevermind"),
        *(group(number, f"Nevermind {number}") for number in range(10, 30)),
        {**group(6, "Nevermind"), "id": "../../x"},
    ]
    recorded.add(search_url(NEVERMIND), {"release-groups": groups})
    found = titles(ask(online, track))
    assert found[:3] == ["NEVERMIND", "Nevermind Sessions", "Nevermind 10"]
    assert len(found) == 12


def test_what_hardly_matches_is_left_out(
    online: TestClient, db: Database, recorded: Recorded
) -> None:
    groups = [group(1, "Other", "Sam"), group(2, "Loud Noise", "Sam"), group(3, "Bleach")]
    recorded.add(search_url(words("loud", "noise", "band")), {"release-groups": groups})
    assert titles(ask(online, album(db), "loud noise band")) == ["Loud Noise"]


def test_an_edition_in_the_name_does_not_hide_the_album(
    online: TestClient, db: Database, recorded: Recorded
) -> None:
    name = "Nevermind (Remastered 2011 Super Deluxe Edition)"
    track = album(db, album=name)
    parts = name.split()
    query = (
        f'(artist:"Nirvana" AND ({" OR ".join(f"releasegroup:{chr(34)}{p}{chr(34)}" for p in parts)}))'  # noqa: E501
        f" OR {words(*parts, 'Nirvana')}"
    )
    recorded.add(search_url(query), {"release-groups": [group(1, "Nevermind")]})
    assert titles(ask(online, track)) == ["Nevermind"]


def test_a_compilation_is_searched_as_it_is_listed(
    online: TestClient, db: Database, recorded: Recorded
) -> None:
    track = album(db, album="Mix", artist="Alex", compilation_detected=True)
    query = f'(artist:"Various Artists" AND (releasegroup:"Mix")) OR {words("Mix", "Various", "Artists")}'  # noqa: E501
    recorded.add(search_url(query), {"release-groups": []})
    assert ask(online, track) == {
        "status": "ok",
        "query": "Mix Various Artists",
        "candidates": [],
    }


@pytest.mark.parametrize(
    ("typed", "sent"),
    [
        ('a "b" \\', ["a", '\\"b\\"']),
        ("title:x AND (y OR *z~2)^3 [1 TO 2] - && !", None),
        ("AC/DC  caf\u00e9\t\u00e9t\u00e9 AC/DC", ["AC/DC", "caf\u00e9", "\u00e9t\u00e9"]),
    ],
)
def test_no_character_that_somebody_types_is_an_operator(
    online: TestClient, db: Database, recorded: Recorded, typed: str, sent: list[str] | None
) -> None:
    sent = sent or ["title:x", "AND", "(y", "OR", "*z~2)^3", "[1", "TO", "2]"]
    recorded.add(search_url(words(*sent)), {"release-groups": []})
    assert ask(online, album(db), typed) == {"status": "ok", "query": typed, "candidates": []}


@pytest.mark.parametrize("typed", ["!!!", "\u00f7 &", '" \\'])
def test_text_without_a_word_is_not_sent(online: TestClient, db: Database, typed: str) -> None:
    assert titles(ask(online, album(db), typed)) == []


def test_an_album_named_by_a_sign_is_searched_by_its_artist(
    online: TestClient, db: Database, recorded: Recorded
) -> None:
    track = album(db, album="\u00f7", artist="Alex")
    groups = [group(1, "Other", "Alex"), group(2, "\u00f7", "Alex")]
    recorded.add(search_url(f'(artist:"Alex") OR {words("Alex")}'), {"release-groups": groups})
    assert titles(ask(online, track)) == ["\u00f7", "Other"]


def test_the_request_stays_short(online: TestClient, db: Database, recorded: Recorded) -> None:
    text = " ".join(f"w{number}" for number in range(180))
    track = album(db, album=text, artist=text)
    sent = [f"w{number}" for number in range(20)]
    recorded.add(search_url(words(*sent)), {"release-groups": []})
    answer = ask(online, track)
    assert answer["status"] == "ok"
    assert answer["query"] == f"{text} {text}"
    assert online.get(f"/api/albums/{track}/cover-candidates?q={'x' * 1001}").status_code == 400


@pytest.mark.parametrize(
    "problem",
    [
        {"status": 503},
        {"status": 400},
        {"body": b"not JSON"},
        {"body": {"other": 1}},
        {"body": httpx.ConnectTimeout("slow")},
    ],
)
def test_no_answer_now_is_later_and_is_not_kept(
    online: TestClient,
    db: Database,
    recorded: Recorded,
    problem: dict[str, Any],
    caplog: pytest.LogCaptureFixture,
) -> None:
    track = album(db)
    recorded.add(search_url(NEVERMIND), **problem)
    recorded.add(search_url(NEVERMIND), SEARCH)
    with caplog.at_level(logging.DEBUG, logger="fig"):
        answer = ask(online, track)
    assert answer == {"status": "later", "query": "Nevermind Nirvana", "candidates": []}
    assert "Nevermind" not in caplog.text
    again = ask(online, track)["status"]
    assert again == ("later" if problem.get("status") == 503 else "ok")  # it asked us to wait


def test_two_people_at_once_each_get_their_own_answer(
    online: TestClient, db: Database, recorded: Recorded
) -> None:
    track = album(db)
    for word in ("one", "two"):
        recorded.add(search_url(words(word)), {"release-groups": [group(1, word)]})
    with ThreadPoolExecutor(4) as pool:
        asked = ["one", "two"] * 2
        found = list(pool.map(lambda word: ask(online, track, word), asked))
    assert [answer["query"] for answer in found] == asked
    assert [titles(answer) for answer in found] == [[word] for word in asked]


def test_an_unknown_track(online: TestClient) -> None:
    assert online.get("/api/albums/99/cover-candidates").status_code == 404
    reply = online.put("/api/albums/99/cover-candidate", json={"id": GROUP})
    assert reply.status_code == 404


# The images.


def test_an_image_is_small_and_is_fetched_once_a_day(
    online: TestClient, recorded: Recorded, clock: Clock
) -> None:
    node = "https://dn000.ca.archive.org/0/items/x/x_thumb250.jpg"
    recorded.add(f"{CAA}/{GROUP}/front-250", status=307, headers={"location": node})
    recorded.add(node, IMAGE, headers={"content-type": "text/html"})
    for id in (GROUP, GROUP.upper()):
        reply = online.get(f"/api/cover-candidates/{id}")
        assert (reply.status_code, reply.content) == (200, IMAGE)
        assert reply.headers["content-type"] == "image/jpeg"
        assert reply.headers["cache-control"] == "private, max-age=86400"
    assert len(recorded.requests) == 2
    clock.time += 24 * 3600
    online.get(f"/api/cover-candidates/{GROUP}")
    assert len(recorded.requests) == 4


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 404},
        {"body": b"<html>"},
        {"body": picture(size=(1200, 10))},
        {"body": picture(format="BMP")},
        {"body": IMAGE + b"x" * 2**20},
    ],
)
def test_a_group_without_a_usable_image(
    online: TestClient, recorded: Recorded, answer: dict[str, Any]
) -> None:
    recorded.add(f"{CAA}/{GROUP}/front-250", **answer)
    for _ in range(2):
        reply = online.get(f"/api/cover-candidates/{GROUP}")
        assert reply.status_code == 404
        assert reply.headers["cache-control"] == "no-store"
    assert len(recorded.requests) == 1


def test_an_image_that_cannot_be_had_now_is_asked_for_again(
    online: TestClient, recorded: Recorded
) -> None:
    url = f"{CAA}/{GROUP}/front-250"
    recorded.add(url, httpx.ConnectTimeout("slow"))
    recorded.add(url, IMAGE)
    reply = online.get(f"/api/cover-candidates/{GROUP}")
    assert (reply.status_code, reply.headers["cache-control"]) == (503, "no-store")
    assert online.get(f"/api/cover-candidates/{GROUP}").status_code == 200


@pytest.mark.parametrize(
    "id",
    [
        "abc",
        GROUP + "0",
        GROUP + "%0A",
        GROUP + "%2F..%2Fx",
        "..%2F" + GROUP[3:],
        GROUP.replace("1", "\u0661"),
        "https:%2F%2Fexample.com",
    ],
)
def test_only_a_musicbrainz_id_gets_into_an_address(
    online: TestClient, db: Database, recorded: Recorded, id: str
) -> None:
    track = album(db)
    assert online.get(f"/api/cover-candidates/{id}").status_code in (400, 404)
    plain = httpx.URL(f"https://example.com/{id}").path[1:]
    reply = online.put(f"/api/albums/{track}/cover-candidate", json={"id": plain})
    assert reply.status_code == 400
    assert recorded.requests == []


def test_the_images_that_are_kept_have_a_limit(
    online: TestClient, recorded: Recorded, monkeypatch: pytest.MonkeyPatch
) -> None:
    app: Any = online.app
    monkeypatch.setattr(app.state.cover_search._pictures, "_most", 2 * (len(IMAGE) + 200))
    for number in (1, 2, 1, 3, 1, 2):
        recorded.add(f"{CAA}/{mbid(number)}/front-250", IMAGE)
        online.get(f"/api/cover-candidates/{mbid(number)}")
    fetched = [int(httpx.URL(url).path.split("/")[2][-12:]) for url in recorded.urls]
    assert fetched == [1, 2, 3, 2]  # 2 had not been used for the longest time


class Crowd(httpx.BaseTransport):
    """Answers only when as many requests as allowed are there, and counts them."""

    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.full = threading.Event()
        self.now = self.most = self.all = 0

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        with self.lock:
            self.all += 1
            self.now += 1
            self.most = max(self.most, self.now)
            if self.now == AT_ONCE:
                self.full.set()
        self.full.wait(10)
        time.sleep(0.1)  # for one too many to arrive
        with self.lock:
            self.now -= 1
        return httpx.Response(200, content=IMAGE)


def test_at_most_four_images_are_fetched_at_once(settings: Settings, db: Database) -> None:
    crowd = Crowd()
    providers = ProviderService(
        db,
        replace(settings, providers_enabled=True),
        transport=crowd,
        resolve=Recorded().resolve,
        shared=Shared(Limits(sleep=lambda _: None)),
    )
    search = CoverSearch(providers)

    async def everyone() -> None:
        await asyncio.gather(*(search.picture(mbid(i)) for i in range(12)))

    asyncio.run(everyone())
    assert crowd.most == AT_ONCE == 4
    asyncio.run(everyone())
    assert crowd.all == 12


# Choosing.


def test_choosing_a_candidate_does_what_an_upload_does(
    online: TestClient, db: Database, recorded: Recorded, settings: Settings
) -> None:
    first, second = album(db), album(db)
    recorded.add(f"{CAA}/{GROUP}/front-1200", IMAGE)
    hash = sha256(IMAGE).hexdigest()
    reply = online.put(f"/api/albums/{second}/cover-candidate", json={"id": GROUP})
    assert (reply.status_code, reply.json()) == (200, {"hash": hash})
    for track in (first, second):
        etag = online.get(f"/api/covers/{track}?size=64").headers["etag"]
        assert etag == f'"{hash}-64"'
    assert (settings.data_dir / "chosen-covers" / hash).read_bytes() == IMAGE
    assert online.get("/api/cover-albums").json()["albums"][0]["source"] == "chosen"


@pytest.mark.parametrize(
    ("answer", "status", "code"),
    [
        ({"status": 404}, 404, "no_image"),
        ({"status": 500}, 503, "unavailable"),
        ({"body": b"text"}, 400, "bad_image"),
    ],
)
def test_a_candidate_that_cannot_be_used_changes_nothing(
    online: TestClient,
    db: Database,
    recorded: Recorded,
    answer: dict[str, Any],
    status: int,
    code: str,
) -> None:
    track = album(db)
    online.put(f"/api/albums/{track}/cover", content=picture())
    before = online.get("/api/cover-albums").json()
    recorded.add(f"{CAA}/{GROUP}/front-1200", **answer)
    reply = online.put(f"/api/albums/{track}/cover-candidate", json={"id": GROUP})
    assert (reply.status_code, reply.json()["error"]["code"]) == (status, code)
    assert online.get("/api/cover-albums").json() == before


def test_with_providers_off_nothing_is_sent(
    settings: Settings, db: Database, recorded: Recorded
) -> None:
    app = create_app(settings)
    providers = ProviderService(db, settings, transport=recorded, resolve=recorded.resolve)
    app.state.cover_search = CoverSearch(providers)
    track = album(db)
    with TestClient(app, headers={"X-Requested-With": "XMLHttpRequest"}) as client:
        answer = ask(client, track, "words")
        assert answer == {"status": "off", "query": "words", "candidates": []}
        assert ask(client, track)["query"] == "Nevermind Nirvana"
        assert client.get(f"/api/cover-candidates/{GROUP}").status_code == 404
        reply = client.put(f"/api/albums/{track}/cover-candidate", json={"id": GROUP})
        assert (reply.status_code, reply.json()["error"]["code"]) == (409, "providers_off")
    assert recorded.requests == []
