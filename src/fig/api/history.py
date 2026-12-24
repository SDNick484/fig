"""GET /api/history."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from fig.api.deps import get_db, require_profile
from fig.db import Database
from fig.history import By, History, read_history

router = APIRouter()

# Far above any time or place in a list, and inside SQLite's integers.
_LARGEST = 2**53


@router.get("/api/history")
def history(
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
    by: By,
    since: Annotated[int, Query(ge=0, le=_LARGEST)] = 0,
    until: Annotated[int, Query(ge=0, le=_LARGEST)] = _LARGEST,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=_LARGEST)] = 0,
) -> History:
    with db.read() as conn:
        return read_history(
            conn, profile_id, by, since=since, until=until, limit=limit, offset=offset
        )
