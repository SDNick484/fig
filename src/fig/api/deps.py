"""Dependencies that routes share."""

import re
from typing import Annotated

from fastapi import Depends, Header, Request

from fig.db import Database
from fig.errors import ApiError

# At most 18 digits, so that the number always fits SQLite's integers.
_ID = re.compile(r"[0-9]{1,18}")


def get_db(request: Request) -> Database:
    db: Database = request.app.state.db
    return db


def require_profile(
    db: Annotated[Database, Depends(get_db)],
    x_fig_profile: Annotated[str | None, Header()] = None,
) -> int:
    """The id of the profile that X-Fig-Profile names."""
    if x_fig_profile is not None and _ID.fullmatch(x_fig_profile):
        profile_id = int(x_fig_profile)
        with db.read() as conn:
            if conn.execute("SELECT 1 FROM profiles WHERE id = ?", (profile_id,)).fetchone():
                return profile_id
    raise ApiError(400, "bad_profile", "X-Fig-Profile must name an existing profile")
