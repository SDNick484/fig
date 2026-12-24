"""GET /api/wiki/{trackId}?about=artist|album|title, and the thumbnails it names.

No profile is asked for: nothing here depends on the listener.

A thumbnail is fetched here, so that browsers never contact Wikimedia for it. It
is kept by CoverStore in a folder of its own, apart from the tracks' covers, with
a note of which address it came from. The request waits a few seconds for it and
otherwise answers without one, while the fetch goes on for the next time. A file
that is gone is fetched again.
"""

import hashlib
import logging
import threading
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request, Response
from fastapi import Path as PathParam

from fig.api.deps import get_db
from fig.api.models import ApiModel
from fig.covers.store import CoverStore
from fig.db import Database
from fig.errors import ApiError
from fig.providers.base import About, Found, TrackQuery, TryLater, WikiPayload, track_query
from fig.providers.service import ProviderService
from fig.providers.wikipedia import IMAGE_HOSTS

log = logging.getLogger(__name__)
router = APIRouter()

THUMBNAIL_WAIT = 3.0  # seconds that the text waits for its picture
THUMBNAIL_SIZE = 300
MOST_THUMBNAIL_BYTES = 2 * 1024 * 1024
_TYPES = frozenset({"image/jpeg", "image/png", "image/webp", "image/gif"})

_lock = threading.Lock()
_fetching: dict[Path, threading.Thread] = {}


class WikiModel(ApiModel):
    status: Literal["found", "none", "later"]
    title: str = ""
    extract: str = ""
    url: str = ""
    thumbnail_url: str | None = None
    source: str = ""


def _store(request: Request) -> CoverStore:
    settings = request.app.state.settings
    return CoverStore(settings.data_dir / "wiki-thumbnails", settings.music_dir)


def _stored(store: CoverStore, note: Path) -> str | None:
    """The hash that the note names, if its file is still there."""
    try:
        found = note.read_text()
        return found if store.path(found, THUMBNAIL_SIZE).is_file() else None
    except (OSError, ValueError):
        return None


def _fetch(providers: ProviderService, store: CoverStore, url: str, note: Path) -> None:
    try:
        response = providers.http("wiki-thumbnail", 0.5).get(url)
        kind = response.headers.get("content-type", "").partition(";")[0].strip().lower()
        if (
            response.status_code != 200
            or response.request.url.host not in IMAGE_HOSTS  # after any redirect
            or kind not in _TYPES
            or len(response.content) > MOST_THUMBNAIL_BYTES
        ):
            log.warning("wiki thumbnail: refused")
            return
        found = store.put(response.content)
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(found)
    except Exception as error:  # only the type: the text may hold the URL
        log.warning("wiki thumbnail: not fetched (%s)", type(error).__name__)
    finally:
        with _lock:
            del _fetching[note]


def _thumbnail(request: Request, url: str) -> str | None:
    """The path on this server of the picture at `url`, or None for now."""
    store = _store(request)
    note = store.root / "from" / hashlib.sha256(url.encode()).hexdigest()
    found = _stored(store, note)
    if found is None:
        with _lock:
            thread = _fetching.get(note)
            if thread is None:
                thread = _fetching[note] = threading.Thread(
                    target=_fetch,
                    args=(request.app.state.providers, store, url, note),
                    daemon=True,
                )
                thread.start()
        thread.join(THUMBNAIL_WAIT)
        found = _stored(store, note)
    return None if found is None else f"/api/wiki/thumbnails/{found}"


@router.get("/api/wiki/thumbnails/{name}")
def thumbnail(
    name: Annotated[str, PathParam(pattern=r"^[0-9a-f]{64}$")], request: Request
) -> Response:
    try:
        image = _store(request).path(name, THUMBNAIL_SIZE).read_bytes()
    except FileNotFoundError:
        raise ApiError(404, "no_thumbnail", "No thumbnail") from None
    # The name is the hash of the image, so it never changes.
    headers = {"Cache-Control": "private, max-age=31536000, immutable"}
    return Response(image, media_type="image/jpeg", headers=headers)


def _query(db: Database, track_id: int, about: About) -> TrackQuery:
    with db.read() as conn:
        query = track_query(conn, track_id, about)
    if query is None:
        raise ApiError(404, "no_track", "No such track")
    return query


@router.get("/api/wiki/{track_id}")
def wiki(
    track_id: Annotated[int, PathParam(ge=1, le=2**63 - 1)],
    about: About,
    request: Request,
    db: Annotated[Database, Depends(get_db)],
) -> WikiModel:
    providers: ProviderService = request.app.state.providers
    result = providers.lookup("wiki", _query(db, track_id, about))
    if isinstance(result, TryLater):
        return WikiModel(status="later")
    if not isinstance(result, Found) or not isinstance(result.value, WikiPayload):
        return WikiModel(status="none")
    page = result.value
    return WikiModel(
        status="found",
        title=page.title,
        extract=page.extract,
        url=page.url,
        thumbnail_url=None if page.thumbnail is None else _thumbnail(request, page.thumbnail),
        source=page.source,
    )
