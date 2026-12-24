"""Dependencies that routes share."""

import re
from typing import Annotated

from fastapi import Depends, Header, Request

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
