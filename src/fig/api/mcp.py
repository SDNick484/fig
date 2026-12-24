"""POST /api/mcp/profile: which profile has an email, asked by the MCP service.

The route is there only when FIG_MCP_SECRET is set. Neither the email nor the secret is
ever logged or put in an answer, so the body is read and checked here, and not by
FastAPI, whose messages could repeat parts of it.
"""

import hmac
import json
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from starlette.concurrency import run_in_threadpool

from fig.api.deps import get_db
from fig.api.models import ApiModel
from fig.db import Database
from fig.errors import ApiError
from fig.profiles import clean_email, find_profile, suggested_id

router = APIRouter()


class McpProfile(ApiModel):
    profile_id: int
    name: str


def _admit(request: Request) -> None:
    """Refuse what came through the tunnel, and what does not know the secret."""
    given = request.headers.getlist("x-fig-mcp-secret")
    secret: str = request.app.state.settings.mcp_secret
    if (
        getattr(request.state, "via_tunnel", False)
        or len(given) != 1
        # The bytes as they were sent, which Starlette reads as Latin-1.
        or not hmac.compare_digest(given[0].encode("latin-1"), secret.encode())
    ):
        raise ApiError(403, "forbidden", "This request is not allowed")


def _email(body: bytes) -> str:
    refused = ApiError(400, "bad_request", 'The body must be {"email": "<address>"}')
    try:
        given = json.loads(body)
        email = clean_email(given.get("email") if isinstance(given, dict) else None)
        if email is None:
            raise refused
        email.encode()  # half of a surrogate pair cannot be given to SQLite
    except (ValueError, RecursionError, ApiError):
        raise refused from None
    return email


def _find(db: Database, email: str) -> McpProfile:
    with db.read() as conn:
        profile_id = suggested_id(conn, email)
        if profile_id is None:
            raise ApiError(404, "not_found", "No profile has that email")
        return McpProfile(profile_id=profile_id, name=find_profile(conn, profile_id)["name"])


@router.post("/api/mcp/profile")
async def profile(request: Request, db: Annotated[Database, Depends(get_db)]) -> McpProfile:
    _admit(request)
    email = _email(await request.body())
    return await run_in_threadpool(_find, db, email)
