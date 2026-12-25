# One job kind per line, as "kind": "module:handler". Append at the end.
from collections.abc import Callable
from typing import Any

from fig.registry import resolve

HANDLERS: dict[str, str] = {
    # "example": "fig.example:run_example",
    "moodbar": "fig.moodbar.job:run_moodbar",
    "moodbar_backfill": "fig.moodbar.job:run_backfill",
    "cover": "fig.covers.fetch_job:run",
    "scan": "fig.library.scanner:run_scan",
    "cover_check": "fig.covers.albums:run_check",
    "listenbrainz": "fig.listenbrainz.job:run",
    "cover_lookup": "fig.covers.lookup_job:run_lookup",
    "similar_artists": "fig.similar.job:run",
}


def load_handlers() -> dict[str, Callable[..., None]]:
    handlers = {}
    for kind, spec in HANDLERS.items():
        handler: Any = resolve(spec)
        if not callable(handler):
            raise TypeError(f"{spec} is not callable")
        handlers[kind] = handler
    return handlers
