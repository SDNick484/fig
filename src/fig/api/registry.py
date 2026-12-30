# One router per line, as "module:name". Append at the end. Routes include the /api prefix.
from fastapi import APIRouter

from fig.registry import resolve

ROUTERS: list[str] = [
    "fig.api.health:router",
    "fig.api.tracks:router",
    "fig.api.playlists:router",
    "fig.api.device:router",
    "fig.api.stats:router",
    "fig.api.context:router",
    "fig.api.collection:router",
    "fig.api.albums:router",
    "fig.api.profiles:router",
    "fig.api.lab:router",
    "fig.api.smart:router",
    "fig.api.covers:router",
    "fig.api.lyrics:router",
    "fig.api.moodbar:router",
    "fig.api.wiki:router",
    "fig.api.stream:router",
    "fig.api.library:router",
    "fig.api.search:router",
    "fig.api.history:router",
    "fig.api.mcp:router",
    "fig.api.cover_albums:router",
    "fig.api.listenbrainz:router",
    "fig.api.cover_search:router",
    "fig.api.similar:router",
    "fig.api.lab_live:router",
    "fig.api.radio:router",
    "fig.api.radio_stream:router",
    "fig.api.radio_directory:router",
]


def load_routers() -> list[APIRouter]:
    routers = []
    for spec in ROUTERS:
        router = resolve(spec)
        if not isinstance(router, APIRouter):
            raise TypeError(f"{spec} is not an APIRouter")
        routers.append(router)
    return routers
