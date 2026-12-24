"""/api/listenbrainz: the ListenBrainz account of the current profile."""

import contextlib
import json
import time
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request

from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel
from fig.config import Settings
from fig.db import Database
from fig.errors import ApiError
from fig.listenbrainz import accounts
from fig.listenbrainz.client import ListenBrainz
from fig.listenbrainz.job import want_sending
from fig.providers.http import Unavailable

router = APIRouter()

_MOST_BODY = 4096

DISABLED = "Requests to other services are turned off on this server, so nothing is sent."
REFUSED = "ListenBrainz refused the token. Paste a new one."
FAILING = "The last try to reach ListenBrainz failed. The plays wait, and fig tries again."


class AccountModel(ApiModel):
    """Never the token."""

    status: Literal["none", "on", "refused", "disabled"]
    user_name: str | None = None
    waiting: int = 0
    past_plays: int = 0
    last_sent_at: int | None = None
    problem: str | None = None


ProfileId = Annotated[int, Depends(require_profile)]
Db = Annotated[Database, Depends(get_db)]


async def read_token(request: Request) -> str:
    """The token in the body.

    Read by hand. A failed validation by pydantic or FastAPI keeps what was sent in the
    exception, and shows it in the exception's text.
    """
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > _MOST_BODY:
            raise ApiError(400, "bad_token", "That is too long to be a ListenBrainz token")
    data: Any = None
    # The error for this is raised below, where it does not refer to the one that quotes the body.
    with contextlib.suppress(ValueError, RecursionError):
        data = json.loads(body)
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, str):
        raise ApiError(400, "bad_request", "The body must be an object with a token")
    return token.strip()


def _model(db: Database, settings: Settings, profile_id: int) -> AccountModel:
    with db.read() as conn:
        account = accounts.load(conn, profile_id)
        counts = None if account is None else accounts.count(conn, account)
    status: Literal["none", "on", "refused", "disabled"] = "on"
    problem = None
    if not settings.providers_enabled:
        status, problem = "disabled", DISABLED
    elif account is None:
        status = "none"
    elif account.refused:
        status, problem = "refused", REFUSED
    elif account.failures:
        problem = FAILING
    if account is None or counts is None:
        return AccountModel(status=status, problem=problem)
    return AccountModel(
        status=status,
        user_name=account.user_name,
        waiting=counts.waiting,
        past_plays=counts.past,
        last_sent_at=counts.last_sent_at,
        problem=problem,
    )


@router.get("/api/listenbrainz")
def read(request: Request, profile_id: ProfileId, db: Db) -> AccountModel:
    return _model(db, request.app.state.settings, profile_id)


@router.put("/api/listenbrainz")
def connect(
    request: Request, profile_id: ProfileId, db: Db, token: Annotated[str, Depends(read_token)]
) -> AccountModel:
    settings: Settings = request.app.state.settings
    listenbrainz: ListenBrainz = request.app.state.listenbrainz
    if not settings.providers_enabled:
        raise ApiError(503, "unavailable", DISABLED)
    try:
        user_name = listenbrainz.user_name(token)
    except Unavailable:
        raise ApiError(
            503, "unavailable", "ListenBrainz could not check the token now. Try again later."
        ) from None
    if user_name is None:
        raise ApiError(400, "bad_token", "ListenBrainz does not know this token")
    with db.write() as conn:
        accounts.connect(conn, profile_id, token, user_name, time.time())
    want_sending(request.app.state.jobs, db, settings, profile_id)
    return _model(db, settings, profile_id)


@router.post("/api/listenbrainz/past")
def send_past(request: Request, profile_id: ProfileId, db: Db) -> AccountModel:
    """Send the plays from before the account was connected too."""
    settings: Settings = request.app.state.settings
    with db.write() as conn:
        accounts.ask_for_past(conn, profile_id)
    want_sending(request.app.state.jobs, db, settings, profile_id)
    return _model(db, settings, profile_id)


@router.delete("/api/listenbrainz")
def disconnect(request: Request, profile_id: ProfileId, db: Db) -> AccountModel:
    with db.write() as conn:
        accounts.disconnect(conn, profile_id)
    return _model(db, request.app.state.settings, profile_id)
