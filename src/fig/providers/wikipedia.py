"""The wiki provider: a Wikipedia article about a track's artist, album, or title.

No article is better than a wrong one, so every doubt answers NotFound.

With a MusicBrainz ID (artist or release group), Wikidata names the article: three
requests. Otherwise, and for titles, Wikipedia is searched and one result has to
pass the checks below: two requests.

Search: https://www.mediawiki.org/wiki/API:Search
Summary: https://en.wikipedia.org/api/rest_v1/#/Page%20content/get_page_summary__title_
(marked stable there). Limits: https://www.mediawiki.org/wiki/Wikimedia_APIs/Rate_limits
"""

import json
import re
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from fig.providers import wikidata
from fig.providers.base import About, Found, NotFound, Result, TrackQuery, WikiPayload
from fig.providers.http import ProviderHttp
from fig.text import fold

SOURCE = "Wikipedia"
IMAGE_HOSTS = frozenset({"upload.wikimedia.org", "thumb.wikimedia.org"})

_LANGUAGE = re.compile(r"[a-z]{2,12}(?:-[a-z0-9]{1,12})*")
_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
_NOBODY = frozenset({"various artists", "various", "va", "unknown artist", "unknown"})
# "X feat. Y" is by X. A bare "feat" is not enough: there is a band called Little Feat.
_FEATURING = re.compile(r"\s+(?:[(\[]\s*(?:feat|ft)\b|(?:feat\.|ft\.|featuring\b)).*", re.I)
# What a tag adds in brackets that no article title has.
_TAG_SUFFIX = re.compile(
    r"\s*[(\[](?:(?:band|album|song|single|ep)|[^()\[\]]*\b(?:remaster(?:ed)?|deluxe|edition"
    r"|expanded|anniversary|bonus|dis[ck] ?\d+|cd ?\d+|version|mono|stereo|feat|ft|featuring)\b"
    r"[^()\[\]]*)[)\]]\s*$",
    re.I,
)
_PAGE_SUFFIX = re.compile(r"\s*\([^()]*\)$")

# English short descriptions, as in "1969 studio album by the Beatles".
_KIND = {
    "album": re.compile(r"\b(?:album|EP|soundtrack|mixtape|compilation|box set)\b", re.I),
    "title": re.compile(r"\b(?:song|single|instrumental|composition|track)\b", re.I),
}
_MUSICIAN = re.compile(
    r"\b(?:band|singer|musician|rapper|composer|songwriter|DJ|disc jockey|orchestra|choir"
    r"|guitarist|pianist|drummer|bassist|violinist|vocalist|supergroup|record producer"
    r"|(?:rock|pop|hip[- ]?hop|music|musical|vocal|electronic|metal|punk|folk|jazz|soul|country"
    r"|rap|indie)\b[\w\s-]*\b(?:group|duo|trio|quartet|ensemble|collective|project))\b",
    re.I,
)
_NOT_A_MUSICIAN = re.compile(
    r"\b(?:album|EP|song|single|soundtrack|film|television|series|book|novel|magazine|game"
    r"|label|festival|venue|discography)\b",
    re.I,
)


@dataclass(frozen=True, slots=True)
class Subject:
    """What the article has to be about."""

    about: About
    name: str
    artist: str  # "" for an artist, and when the tags name none
    prop: str  # the Wikidata property of `mbid`
    mbid: str  # "" when Wikipedia has to be searched


def _tag(text: str) -> str:
    text = " ".join(text.split())
    while (shorter := _TAG_SUFFIX.sub("", text)) != text and shorter:
        text = shorter
    return text


def _artist(text: str) -> str:
    name = _tag(_FEATURING.sub("", text))
    return "" if name.casefold() in _NOBODY else name


def subject(q: TrackQuery) -> Subject | None:
    """None when the tags lack what is needed, and so no request is made."""
    prop, mbid = "", ""
    if q.about == "artist":
        name, artist = _artist(q.artist), ""
        prop, mbid = wikidata.ARTIST_ID, q.mb_artist_id
    elif q.about == "album":
        name = _tag(q.album)
        own = "" if q.compilation else _artist(q.album_artist)
        artist = own or _artist(q.artist)
        prop, mbid = wikidata.RELEASE_GROUP_ID, q.mb_release_group_id
    elif q.about == "title":
        name, artist = _tag(q.title), _artist(q.artist)
    else:
        return None
    mbid = mbid.strip().lower()
    mbid = mbid if _UUID.fullmatch(mbid) else ""
    if not name or (not mbid and q.about != "artist" and not artist):
        return None
    return Subject(q.about, name, artist, prop, mbid)


def _words(text: str) -> str:
    """For comparing: no case, accents, or punctuation."""
    folded = fold(text) or ""
    plain = re.sub(r"['\u2019`]", "", folded.replace("&", " and "))
    return " ".join(re.sub(r"[^\w]+", " ", plain).split()) or folded.strip()  # "!!!" is a band


def _mentions(text: str, name: str) -> bool:
    return f" {_words(name)} " in f" {_words(text)} "


def _is_named(title: str, name: str) -> bool:
    """Equal, apart from a bracketed suffix such as "(band)"."""
    wanted = _words(name)
    return wanted in (_words(title), _words(_PAGE_SUFFIX.sub("", title)))


def _fits(page: dict[str, object], s: Subject, language: str) -> bool:
    title = str(page.get("title", ""))
    pageprops = page.get("pageprops")
    if isinstance(pageprops, dict) and "disambiguation" in pageprops:
        return False
    if not _is_named(title, s.name):
        return False
    description = str(page.get("description", ""))
    if s.about == "artist":
        return bool(_MUSICIAN.search(description)) and not _NOT_A_MUSICIAN.search(description)
    if not _mentions(str(page.get("extract", "")), s.artist):
        return False
    if language != "en":
        # No kind to check, so a self-titled album would be answered with the band.
        return _words(s.name) != _words(s.artist)
    # The short description says what it is, and often whose.
    by = re.search(r"\bby (.+)", description)
    return bool(_KIND[s.about].search(description)) and (by is None or _mentions(by[1], s.artist))


def _search(s: Subject, language: str, http: ProviderHttp) -> str | None:
    """The one article that fits, or None when there is none or more than one."""
    name = " ".join(re.sub(r'["\\]', " ", s.name).split())
    artist = " ".join(re.sub(r'["\\:]', " ", s.artist).split())
    what = {"artist": "music", "album": f"{artist} album", "title": f"{artist} song"}[s.about]
    if language != "en":
        what = artist
    data = wikidata.api_get(
        f"https://{language}.wikipedia.org/w/api.php",
        {
            "action": "query",
            "generator": "search",
            "gsrsearch": f'intitle:"{name}" {what}',
            "gsrnamespace": 0,
            "gsrlimit": 10,
            "prop": "pageprops|description|extracts",
            "ppprop": "disambiguation",
            "exintro": 1,
            "explaintext": 1,
            "exlimit": "max",
        },
        http,
    )
    pages = data.get("query", {}).get("pages", [])  # no "query" when nothing matched
    fitting = [str(page["title"]) for page in pages if _fits(page, s, language)]
    return fitting[0] if len(fitting) == 1 else None


def _address(url: object, hosts: frozenset[str] | set[str]) -> str | None:
    """`url` without query or fragment, if it is plain https on one of `hosts`."""
    try:
        parsed = httpx.URL(str(url))
    except httpx.InvalidURL:
        return None
    if parsed.scheme != "https" or parsed.host not in hosts or parsed.userinfo or parsed.port:
        return None
    return str(parsed.copy_with(query=None, fragment=None))


def fetch_summary(title: str, lang: str, http: ProviderHttp) -> WikiPayload | None:
    """An article's summary, or None for a missing or disambiguation page.

    Only this function knows the URL: Wikimedia has been moving the service
    behind it.
    """
    path = quote(title.replace(" ", "_"), safe="")
    response = http.get(f"https://{lang}.wikipedia.org/api/rest_v1/page/summary/{path}")
    if response.status_code == 404:
        return None
    response.raise_for_status()
    data = response.json()
    if data["type"] != "standard":
        return None
    url = _address(data["content_urls"]["desktop"]["page"], {f"{lang}.wikipedia.org"})
    extract = str(data.get("extract", "")).strip()  # plain text; extract_html is not read
    if url is None or not extract:
        return None
    image = data.get("thumbnail")
    thumbnail = _address(image["source"], IMAGE_HOSTS) if image else None
    return WikiPayload(str(data["title"]), extract, url, thumbnail, SOURCE)


class WikipediaProvider:
    name = "wikipedia"
    kind = "wiki"
    min_interval = 0.5  # the limit is 200 requests a minute

    def cache_key(self, q: TrackQuery) -> str:
        s = subject(q)
        parts = [] if s is None else [s.name, s.artist, s.mbid]
        return json.dumps([q.about, q.language, *parts], ensure_ascii=False)

    def fetch(self, q: TrackQuery, http: ProviderHttp) -> Result[WikiPayload]:
        s = subject(q)
        language = q.language.strip().lower()
        if s is None or not _LANGUAGE.fullmatch(language):
            return NotFound()
        if s.mbid:
            title = wikidata.article_title(s.prop, s.mbid, language, http)
        elif s.about == "artist" and language != "en":
            title = None  # only English descriptions can tell a band from the word it is named by
        else:
            title = _search(s, language, http)
        page = None if title is None else fetch_summary(title, language, http)
        return NotFound() if page is None else Found(page)


PROVIDER = WikipediaProvider()
