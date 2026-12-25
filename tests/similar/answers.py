"""Made-up answers of MusicBrainz and ListenBrainz, in the shape of the real ones."""

from typing import Any

import httpx

from fig.providers.listenbrainz_artists import ALGORITHM, ARTISTS, SIMILAR

THIS = "11111111-1111-4111-8111-11111111111a"
OTHER = "22222222-2222-4222-8222-22222222222b"
VARIOUS = "89ad4ac3-39f7-470e-963a-56509c546377"  # MusicBrainz's entry for various artists


def _search(url: str, query: str) -> str:
    return str(httpx.URL(url, params={"query": query, "fmt": "json", "limit": 100}))


def albums_url(artist: str, *albums: str) -> str:
    titles = " OR ".join(f'releasegroup:"{album}"' for album in albums)
    titles = f"({titles})" if len(albums) > 1 else titles
    url = "https://musicbrainz.org/ws/2/release-group/"
    return _search(url, f'{titles} AND artist:"{artist}"')


def artists_url(artist: str) -> str:
    return _search(ARTISTS, f'artist:"{artist}"')


def similar_url(mbid: str) -> str:
    return str(httpx.URL(SIMILAR, params={"artist_mbids": mbid, "algorithm": ALGORITHM}))


def group(title: str, mbid: str, name: str = "", kind: str = "Album") -> dict[str, Any]:
    """A release group. Without a name it is by The Examples, or by Secret if so titled."""
    name = name or ("Secret" if title == "Secret" else "The Examples")
    credit = {"name": name, "artist": {"id": mbid, "name": name, "sort-name": name}}
    return {
        "id": f"33333333-3333-4333-8333-{abs(hash((title, mbid, kind))) % 10**12:012}",
        "title": title,
        "primary-type": kind,
        "artist-credit": [credit],
    }


def artist(mbid: str, name: str) -> dict[str, Any]:
    return {"id": mbid, "type": "Group", "score": 100, "name": name, "sort-name": name}


def similar(*artists: tuple[str, int]) -> list[dict[str, Any]]:
    return [
        {
            "artist_mbid": f"44444444-4444-4444-8444-{place:012}",
            "name": name,
            "comment": "",
            "type": "Group",
            "gender": None,
            "score": score,
            "reference_mbid": THIS,
        }
        for place, (name, score) in enumerate(artists)
    ]
