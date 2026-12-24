"""The wiki provider and its route, against recorded and hand-made answers."""

import json
import threading
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
import pytest
from fastapi.testclient import TestClient

from fig.api import wiki as wiki_api
from fig.config import Settings
from fig.covers.store import CoverStore
from fig.db import Database
from fig.providers import wikidata
from fig.providers.base import Found, NotFound, TrackQuery
from fig.providers.http import Limits
from fig.providers.service import ProviderService, Shared
from fig.providers.wikipedia import PROVIDER, fetch_summary, subject
from tests.covers.images import picture
from tests.factories import make_track
from tests.providers.fake import Recorded

ANSWERS = Path(__file__).parent / "wiki"
MBID = "a74b1b7f-71a5-4011-9441-d0b5e4122711"
IMAGE = "https://thumb.wikimedia.org/wikipedia/commons/thumb/a/ab/x.jpg/330px-x.jpg"
NOTHING: dict[str, Any] = {"batchcomplete": True}


def recording(name: str) -> dict[str, Any]:
    data: dict[str, Any] = json.loads((ANSWERS / f"{name}.json").read_text())
    return data


def search_url(text: str, lang: str = "en") -> str:
    params: dict[str, str | int] = {
        "action": "query",
        "generator": "search",
        "gsrsearch": text,
        "gsrnamespace": 0,
        "gsrlimit": 10,
        "prop": "pageprops|description|extracts",
        "ppprop": "disambiguation",
        "exintro": 1,
        "explaintext": 1,
        "exlimit": "max",
        "format": "json",
        "formatversion": 2,
    }
    return str(httpx.URL(f"https://{lang}.wikipedia.org/w/api.php", params=params))


def summary_url(title: str, lang: str = "en") -> str:
    path = quote(title.replace(" ", "_"), safe="")
    return f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{path}"


def summary(title: str, **more: object) -> dict[str, Any]:
    page = f"https://en.wikipedia.org/wiki/{quote(title.replace(' ', '_'))}"
    return {
        "type": "standard",
        "title": title,
        "extract": "Plain words.",
        "content_urls": {"desktop": {"page": page}},
        **more,
    }


def results(*pages: tuple[str, str, str]) -> dict[str, Any]:
    found = [{"title": t, "description": d, "extract": e} for t, d, e in pages]
    return {"batchcomplete": True, "query": {"pages": found}}


def q(about: str, **tags: Any) -> TrackQuery:
    return TrackQuery(track_id=1, about=about, **tags)  # type: ignore[arg-type]


def title_of(recorded: Recorded, query: TrackQuery) -> str | None:
    result = PROVIDER.fetch(query, recorded.http())
    if isinstance(result, NotFound):
        return None
    assert isinstance(result, Found)
    return result.value.title


def add_sitelink(recorded: Recorded, prop: str) -> None:
    params = {"action": "query", "list": "search", "srlimit": "2", "format": "json"}
    params |= {"srsearch": f"haswbstatement:{prop}={MBID}", "formatversion": "2"}
    recorded.add(str(httpx.URL(wikidata.API, params=params)), recording("wikidata_search"))
    params = {"action": "wbgetentities", "ids": "Q44190", "props": "sitelinks"}
    params |= {"sitefilter": "enwiki", "format": "json", "formatversion": "2"}
    recorded.add(str(httpx.URL(wikidata.API, params=params)), recording("wikidata_sitelinks"))


@pytest.mark.parametrize(
    ("about", "prop", "tags"),
    [
        ("artist", "P434", {"artist": "Radiohead", "mb_artist_id": MBID}),
        ("album", "P436", {"album": "Any", "mb_release_group_id": MBID}),
    ],
)
def test_an_id_goes_through_wikidata(
    recorded: Recorded, about: str, prop: str, tags: dict[str, str]
) -> None:
    add_sitelink(recorded, prop)
    recorded.add(summary_url("Radiohead"), recording("summary_radiohead"))
    result = PROVIDER.fetch(q(about, **tags), recorded.http())
    assert isinstance(result, Found)
    page = result.value
    assert page.title == "Radiohead"
    assert page.url == "https://en.wikipedia.org/wiki/Radiohead"
    assert page.source == "Wikipedia"
    assert page.extract.startswith("Radiohead are an English rock band")
    assert "<" not in page.extract
    assert page.thumbnail is not None and page.thumbnail.startswith("https://thumb.wikimedia.org/")
    assert "?" not in page.thumbnail
    assert len(recorded.requests) == 3


@pytest.mark.parametrize("hits", [[], [{"title": "Q1"}, {"title": "Q2"}]])
def test_an_id_on_no_item_or_two_is_nothing(recorded: Recorded, hits: list[Any]) -> None:
    params = {"action": "query", "list": "search", "srlimit": "2", "format": "json"}
    params |= {"srsearch": f"haswbstatement:P434={MBID}", "formatversion": "2"}
    recorded.add(str(httpx.URL(wikidata.API, params=params)), {"query": {"search": hits}})
    assert title_of(recorded, q("artist", artist="Radiohead", mb_artist_id=MBID)) is None


def test_an_id_that_is_not_a_uuid_is_not_searched_for(recorded: Recorded) -> None:
    s = subject(q("artist", artist="Radiohead", mb_artist_id="x|P31=Q5"))
    assert s is not None and s.mbid == ""


@pytest.mark.parametrize(
    ("about", "tags", "search", "answer", "title"),
    [
        # An album that others have recorded under the same name, and a road.
        (
            "album",
            {"album": "Abbey Road", "artist": "The Beatles"},
            'intitle:"Abbey Road" The Beatles album',
            "search_abbey_road",
            "Abbey Road",
        ),
        # An edition suffix in the tag.
        (
            "album",
            {"album": "Abbey Road (2019 Remaster)", "artist": "The Beatles"},
            'intitle:"Abbey Road" The Beatles album',
            "search_abbey_road",
            "Abbey Road",
        ),
        # A title that is a common phrase, with a disambiguation page and a film.
        (
            "title",
            {"title": "Yesterday", "artist": "The Beatles"},
            'intitle:"Yesterday" The Beatles song',
            "search_yesterday",
            "Yesterday (song)",
        ),
        # A band whose name is an ordinary word, with a trailing "(band)".
        ("artist", {"artist": "Queen"}, 'intitle:"Queen" music', "search_queen", "Queen (band)"),
        (
            "artist",
            {"artist": "Nirvana"},
            'intitle:"Nirvana" music',
            "search_nirvana",
            "Nirvana (band)",
        ),
        # A tag without the accent.
        ("artist", {"artist": "Bjork"}, 'intitle:"Bjork" music', "search_bjork", "Björk"),
        # Only the first of "X feat. Y".
        (
            "artist",
            {"artist": "Björk feat. Someone Else"},
            'intitle:"Björk" music',
            "search_bjork",
            "Björk",
        ),
    ],
)
def test_search_picks_the_right_article(
    recorded: Recorded,
    about: str,
    tags: dict[str, str],
    search: str,
    answer: str,
    title: str,
) -> None:
    recorded.add(search_url(search), recording(answer))
    recorded.add(summary_url(title), summary(title))
    assert title_of(recorded, q(about, **tags)) == title
    assert len(recorded.requests) == 2


@pytest.mark.parametrize(
    ("about", "tags", "search", "answer"),
    [
        # Self-titled, six times over: the band's own article is not an album.
        (
            "album",
            {"album": "Weezer", "artist": "Weezer"},
            'intitle:"Weezer" Weezer album',
            recording("search_weezer"),
        ),
        # The same album name by another artist.
        (
            "album",
            {"album": "Abbey Road", "artist": "George Benson"},
            'intitle:"Abbey Road" George Benson album',
            recording("search_abbey_road"),
        ),
        # The description names another artist, though the extract mentions ours.
        (
            "album",
            {"album": "Covered", "artist": "Alex"},
            'intitle:"Covered" Alex album',
            results(("Covered", "2001 album by Sam", "Sam covers songs by Alex.")),
        ),
        # An artist named by a word that every extract holds is not enough of a match.
        (
            "album",
            {"album": "Tago Mago", "artist": "Can"},
            'intitle:"Tago Mago" Can album',
            results(("Tago Mago", "1971 album by Sam", "You can hear it.")),
        ),
        # A compilation: its article does not mention the track's artist.
        (
            "album",
            {"album": "Now Then", "artist": "Alex", "compilation": True},
            'intitle:"Now Then" Alex album',
            results(("Now Then", "1999 compilation album", "A compilation of hits.")),
        ),
        # The word itself, not a band.
        (
            "artist",
            {"artist": "Nirvana"},
            'intitle:"Nirvana" music',
            results(("Nirvana", "Liberation in Indian religions", "Nirvana is a concept.")),
        ),
        # Two bands of one name.
        (
            "artist",
            {"artist": "Nirvana"},
            'intitle:"Nirvana" music',
            results(
                ("Nirvana (band)", "American rock band", "x"),
                ("Nirvana (British band)", "English rock band", "x"),
            ),
        ),
        (
            "artist",
            {"artist": "Alex"},
            'intitle:"Alex" music',
            {
                "query": {
                    "pages": [
                        {
                            "title": "Alex",
                            "description": "Singers",
                            "pageprops": {"disambiguation": ""},
                        }
                    ]
                }
            },
        ),
        ("artist", {"artist": "Nobody Atall"}, 'intitle:"Nobody Atall" music', NOTHING),
    ],
)
def test_search_shows_nothing_when_in_doubt(
    recorded: Recorded, about: str, tags: dict[str, Any], search: str, answer: dict[str, Any]
) -> None:
    recorded.add(search_url(search), answer)
    assert title_of(recorded, q(about, **tags)) is None
    assert len(recorded.requests) == 1


@pytest.mark.parametrize(
    ("about", "tags"),
    [
        ("artist", {}),
        ("artist", {"artist": "  "}),
        ("artist", {"artist": "Various Artists", "mb_artist_id": MBID}),
        ("album", {"artist": "Alex", "mb_release_group_id": MBID}),
        ("album", {"album": "Quiet"}),
        ("title", {"artist": "Alex"}),
        ("title", {"title": "Quiet"}),
    ],
)
def test_missing_tags_make_no_request(recorded: Recorded, about: str, tags: dict[str, str]) -> None:
    assert title_of(recorded, q(about, **tags)) is None
    assert recorded.requests == []


def test_a_compilation_uses_the_tracks_artist() -> None:
    tags = {"album": "Now", "artist": "Alex", "album_artist": "Sam"}
    plain, mixed = subject(q("album", **tags)), subject(q("album", compilation=True, **tags))
    assert plain is not None and mixed is not None
    assert (plain.artist, mixed.artist) == ("Sam", "Alex")


def test_a_band_that_is_called_feat_keeps_its_name() -> None:
    s = subject(q("artist", artist="Little Feat"))
    assert s is not None and s.name == "Little Feat"


def test_another_language_searches_only_what_it_can_check(recorded: Recorded) -> None:
    assert title_of(recorded, q("artist", artist="Nirvana", language="de")) is None
    assert recorded.requests == []
    recorded.add(search_url('intitle:"Weezer" Weezer', "de"), results(("Weezer", "Band", "Weezer")))
    assert title_of(recorded, q("album", album="Weezer", artist="Weezer", language="de")) is None


def test_a_language_that_is_not_one_makes_no_request(recorded: Recorded) -> None:
    query = q("artist", artist="Alex", mb_artist_id=MBID, language="example.com/x")
    assert title_of(recorded, query) is None
    assert recorded.requests == []


def test_the_key_holds_about_and_language() -> None:
    keys = {
        PROVIDER.cache_key(q(about, title="A", album="A", artist="B", language=lang))
        for about in ("artist", "album", "title")
        for lang in ("en", "de")
    }
    assert len(keys) == 6


@pytest.mark.parametrize(
    "answer",
    [
        recording("summary_mercury"),
        summary("Mercury", extract=""),
        summary("Mercury", content_urls={"desktop": {"page": "https://example.com/wiki/x"}}),
        summary("Mercury", content_urls={"desktop": {"page": "http://en.wikipedia.org/wiki/x"}}),
    ],
)
def test_summaries_that_are_not_shown(recorded: Recorded, answer: dict[str, Any]) -> None:
    recorded.add(summary_url("Mercury"), answer)
    assert fetch_summary("Mercury", "en", recorded.http()) is None


def test_a_missing_page_and_a_slash_in_a_title(recorded: Recorded) -> None:
    recorded.add(summary_url("AC/DC"), status=404)
    assert fetch_summary("AC/DC", "en", recorded.http()) is None
    assert recorded.requests[0].url.raw_path.endswith(b"/AC%2FDC")


def test_a_picture_from_elsewhere_is_left_out(recorded: Recorded) -> None:
    recorded.add(summary_url("A"), summary("A", thumbnail={"source": "https://example.com/a.jpg"}))
    page = fetch_summary("A", "en", recorded.http())
    assert page is not None and page.thumbnail is None


# The route


class Wiki:
    def __init__(
        self, client: TestClient, db: Database, settings: Settings, recorded: Recorded
    ) -> None:
        self.client, self.db, self.recorded = client, db, recorded
        self.settings = settings
        self.turn(on=True)
        with db.write() as conn:
            self.track = make_track(conn, artist="Radiohead", mb_artist_id=MBID)

    def turn(self, *, on: bool) -> None:
        self.client.app.state.providers = ProviderService(  # type: ignore[attr-defined]
            self.db,
            replace(self.settings, providers_enabled=on),
            transport=self.recorded,
            resolve=self.recorded.resolve,
            shared=Shared(Limits(sleep=lambda _: None)),
        )

    def get(self) -> dict[str, Any]:
        response = self.client.get(f"/api/wiki/{self.track}?about=artist")
        assert response.status_code == 200
        body: dict[str, Any] = response.json()
        return body

    def add_article(self, **more: object) -> None:
        add_sitelink(self.recorded, "P434")
        more = {"thumbnail": {"source": IMAGE}, **more}
        self.recorded.add(summary_url("Radiohead"), summary("Radiohead", **more))


@pytest.fixture
def wiki(
    client: TestClient, db: Database, settings: Settings, recorded: Recorded
) -> Iterator[Wiki]:
    yield Wiki(client, db, settings, recorded)


def add_image(recorded: Recorded, body: bytes, kind: str = "image/jpeg", status: int = 200) -> None:
    recorded.add(IMAGE, body, status=status, headers={"content-type": kind})


def test_the_route_serves_the_article_and_its_picture(wiki: Wiki) -> None:
    wiki.add_article()
    add_image(wiki.recorded, picture(format="JPEG", size=(330, 330)))
    body = wiki.get()
    path = body.pop("thumbnailUrl")
    assert body == {
        "status": "found",
        "title": "Radiohead",
        "extract": "Plain words.",
        "url": "https://en.wikipedia.org/wiki/Radiohead",
        "source": "Wikipedia",
    }
    assert path.startswith("/api/wiki/thumbnails/")
    image = wiki.client.get(path)
    assert image.status_code == 200
    assert image.headers["content-type"] == "image/jpeg"
    requests = len(wiki.recorded.requests)
    assert wiki.get()["thumbnailUrl"] == path
    assert len(wiki.recorded.requests) == requests
    # No track's cover was touched.
    with wiki.db.read() as conn:
        assert conn.execute("SELECT COUNT(*) FROM covers").fetchone()[0] == 0
    assert not (wiki.settings.data_dir / "covers").exists()


def test_a_picture_file_that_is_gone_is_fetched_again(wiki: Wiki) -> None:
    wiki.add_article()
    add_image(wiki.recorded, picture(format="JPEG"))
    path = wiki.get()["thumbnailUrl"]
    store = CoverStore(wiki.settings.data_dir / "wiki-thumbnails", wiki.settings.music_dir)
    store.path(path.rsplit("/", 1)[1], 300).unlink()
    assert wiki.client.get(path).status_code == 404
    requests = len(wiki.recorded.requests)
    assert wiki.get()["thumbnailUrl"] == path
    assert len(wiki.recorded.requests) == requests + 1


@pytest.mark.parametrize(
    ("body", "kind", "status"),
    [
        (b"<svg/>", "image/svg+xml", 200),
        (b"not an image", "image/jpeg", 200),
        (picture(), "text/html", 200),
        (picture(), "image/png", 404),
        (picture() + bytes(wiki_api.MOST_THUMBNAIL_BYTES), "image/png", 200),
    ],
)
def test_a_bad_picture_gives_the_text_alone(
    wiki: Wiki, body: bytes, kind: str, status: int
) -> None:
    wiki.add_article()
    add_image(wiki.recorded, body, kind, status)
    answer = wiki.get()
    assert (answer["status"], answer["thumbnailUrl"]) == ("found", None)


def test_a_redirect_to_another_host_is_refused(wiki: Wiki) -> None:
    wiki.add_article()
    elsewhere = "https://example.com/a.png"
    wiki.recorded.add(IMAGE, status=302, headers={"location": elsewhere})
    wiki.recorded.add(elsewhere, picture(), headers={"content-type": "image/png"})
    assert wiki.get()["thumbnailUrl"] is None


def test_a_slow_picture_does_not_hold_up_the_text(
    wiki: Wiki, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = threading.Event()
    answer = wiki.recorded.handle_request

    def slow(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "thumb.wikimedia.org":
            assert release.wait(10)
        return answer(request)

    monkeypatch.setattr(wiki.recorded, "handle_request", slow)
    monkeypatch.setattr(wiki_api, "THUMBNAIL_WAIT", 0.05)
    wiki.add_article()
    add_image(wiki.recorded, picture(format="JPEG"))
    assert wiki.get()["thumbnailUrl"] is None
    (thread,) = wiki_api._fetching.values()
    release.set()
    thread.join(10)
    assert wiki.get()["thumbnailUrl"] is not None


def test_with_providers_off_there_is_no_request(wiki: Wiki) -> None:
    wiki.turn(on=False)
    assert wiki.get() == {
        "status": "none",
        "title": "",
        "extract": "",
        "url": "",
        "thumbnailUrl": None,
        "source": "",
    }
    assert wiki.recorded.requests == []


def test_a_server_error_is_later(wiki: Wiki) -> None:
    params = {"action": "query", "list": "search", "srlimit": "2", "format": "json"}
    params |= {"srsearch": f"haswbstatement:P434={MBID}", "formatversion": "2"}
    url = str(httpx.URL(wikidata.API, params=params))
    wiki.recorded.add(url, {"error": {"code": "x"}})
    assert wiki.get()["status"] == "later"


@pytest.mark.parametrize(
    ("path", "status"),
    [
        ("/api/wiki/999999?about=artist", 404),
        ("/api/wiki/1", 400),
        ("/api/wiki/1?about=composer", 400),
        ("/api/wiki/thumbnails/" + "0" * 64, 404),
        ("/api/wiki/thumbnails/nope", 400),
    ],
)
def test_bad_requests(client: TestClient, path: str, status: int) -> None:
    assert client.get(path).status_code == status
