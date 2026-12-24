"""Which Wikipedia article belongs to a MusicBrainz ID, according to Wikidata.

Two requests: the items that have the ID, then the item's sitelink. MusicBrainz
itself is not asked.

https://www.mediawiki.org/wiki/Help:Extension:WikibaseCirrusSearch
https://www.wikidata.org/w/api.php?action=help&modules=wbgetentities
"""

from typing import Any

from fig.providers.http import ProviderHttp

API = "https://www.wikidata.org/w/api.php"
ARTIST_ID = "P434"
RELEASE_GROUP_ID = "P436"


def api_get(url: str, params: dict[str, str | int], http: ProviderHttp) -> Any:
    """One MediaWiki Action API call. An error it reports is raised, and so not cached."""
    response = http.get(url, {**params, "format": "json", "formatversion": 2})
    response.raise_for_status()
    data = response.json()
    if "error" in data:
        raise ValueError("the API reported an error")
    return data


def article_title(prop: str, mbid: str, language: str, http: ProviderHttp) -> str | None:
    """The article in `language` of the one item whose `prop` is `mbid`.

    `mbid` must already be known to be a UUID: it becomes part of a search.
    """
    search: dict[str, str | int] = {"action": "query", "list": "search", "srlimit": 2}
    found = api_get(API, {**search, "srsearch": f"haswbstatement:{prop}={mbid}"}, http)
    items = found["query"]["search"]
    if len(items) != 1:  # none, or an ID on two items: which one is meant is unknown
        return None
    item = items[0]["title"]
    site = f"{language.replace('-', '_')}wiki"
    entities = api_get(
        API,
        {"action": "wbgetentities", "ids": item, "props": "sitelinks", "sitefilter": site},
        http,
    )
    link = entities["entities"][item].get("sitelinks", {}).get(site)
    return None if link is None else str(link["title"])
