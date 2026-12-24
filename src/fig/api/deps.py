"""Dependencies that routes share."""

import re
from typing import Annotated

from fastapi import Depends, Header, Request
from starlette.requests import ClientDisconnect

from fig.db import Database
from fig.errors import ApiError

# At most 18 digits, so that the number always fits SQLite's integers.
_ID = re.compile(r"[0-9]{1,18}")


def parse_id(text: str) -> int | None:
    """The id that a header or a path names, or None if it cannot be one."""
    return int(text) if _ID.fullmatch(text) else None


def get_db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def require_profile(
    db: Annotated[Database, Depends(get_db)],
    x_fig_profile: Annotated[str | None, Header()] = None,
) -> int:
    """The id of the profile that X-Fig-Profile names."""
    profile_id = None if x_fig_profile is None else parse_id(x_fig_profile)
    if profile_id is not None:
        with db.read() as conn:
            if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone():
                return profile_id
    raise ApiError(400, "bad_profile", "X-Fig-Profile must name an existing profile")


async def read_body(request: Request, most: int, name: str) -> bytes:
    """The body, or 413 as soon as it is known to be larger than `most` bytes.

    `name` begins the sentence of an error, as "The image".
    """
    too_large = ApiError(413, "too_large", f"{name} is larger than {most // 2**20} MB")
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > most:
        raise too_large
    body = bytearray()
    try:
        async for chunk in request.stream():
            body += chunk
            if len(body) > most:
                raise too_large
    except ClientDisconnect:
        # A page that closes or reloads can take its request with it. Nobody gets this answer.
        raise ApiError(400, "bad_request", f"{name} did not arrive in full") from None
    return bytes(body)
