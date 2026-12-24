"""GET and PUT /api/device/state: a copy of one device's working state.

Browser storage can be cleared, so the client also keeps its state here, under a
random ID in a cookie. The state is JSON that only the client reads. It is kept
per device and profile.
"""

import json
import re
import secrets
import time
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.concurrency import run_in_threadpool
from starlette.requests import ClientDisconnect

from fig.api.deps import get_db, require_profile
from fig.db import Database
from fig.errors import ApiError

router = APIRouter()

COOKIE = "fig_device"
COOKIE_SECONDS = 400 * 24 * 60 * 60
UNUSED_SECONDS = 365 * 24 * 60 * 60
MOST_BYTES = 1024 * 1024
_DEVICE_ID = re.compile(r"[0-9a-f]{32}")

ProfileId = Annotated[int, Depends(require_profile)]
Db = Annotated[Database, Depends(get_db)]


def _device_id(request: Request, response: Response) -> str:
    """This device's ID, and its cookie on the response.

    The cookie is sent every time, so a device in use keeps it past 400 days.
    """
    device = request.cookies.get(COOKIE, "")
    if not _DEVICE_ID.fullmatch(device):
        device = secrets.token_hex(16)
    response.set_cookie(
        COOKIE,
        device,
        max_age=COOKIE_SECONDS,
        httponly=True,
        samesite="lax",
        # At home the app is plain HTTP, where a Secure cookie never comes back.
        secure=getattr(request.state, "via_tunnel", False),
    )
    return device


async def _read_body(request: Request) -> bytes:
    """The body, or 413 as soon as it is known to be too large."""
    too_large = ApiError(413, "too_large", "The state is larger than 1 MB")
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > MOST_BYTES:
        raise too_large
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > MOST_BYTES:
                raise too_large
    except ClientDisconnect:
        # A page that closes or reloads can take its last save with it. Nobody gets this answer.
        raise ApiError(400, "bad_request", "The state did not arrive in full") from None
    return bytes(body)


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def parse_state(body: bytes) -> str:
    """The body as text, checked to be JSON that a browser can read back."""
    try:
        text = body.decode("utf-8")
        json.loads(text, parse_constant=_refuse_constant)
    except (ValueError, RecursionError) as error:
        raise ApiError(400, "bad_request", "The state must be JSON") from error
    return text


def _store(db: Database, device: str, profile_id: int, state: str) -> None:
    now = int(time.time())
    with db.write() as conn:
        # Uses the index on updated_at, so it costs little when nothing is old.
        conn.execute("DELETE FROM device_state WHERE updated_at < ?", (now - UNUSED_SECONDS,))
        conn.execute(
            "INSERT INTO device_state (device_id, profile_id, state, updated_at)"
            " VALUES (?, ?, ?, ?) ON CONFLICT (device_id, profile_id)"
            " DO UPDATE SET state = excluded.state, updated_at = excluded.updated_at",
            (device, profile_id, state, now),
        )


@router.get("/api/device/state")
def read_state(request: Request, profile_id: ProfileId, db: Db) -> Response:
    """The stored JSON as it was sent, or null."""
    cookie = Response()
    device = _device_id(request, cookie)
    with db.read() as conn:
        row = conn.execute(
            "SELECT state FROM device_state WHERE device_id = ? AND profile_id = ?",
            (device, profile_id),
        ).fetchone()
    return Response(
        "null" if row is None else row["state"],
        media_type="application/json",
        headers={"Cache-Control": "no-store", "Set-Cookie": cookie.headers["set-cookie"]},
    )


@router.put("/api/device/state", status_code=204)
async def write_state(request: Request, profile_id: ProfileId, db: Db) -> Response:
    state = parse_state(await _read_body(request))
    response = Response(status_code=204)
    device = _device_id(request, response)
    await run_in_threadpool(_store, db, device, profile_id, state)
    return response
