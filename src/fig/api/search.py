"""POST /api/search: songs by the filter bar's text, or by a smart playlist's rules."""

import sqlite3
import time
from dataclasses import replace
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import Field, StrictInt, StrictStr

from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel, TrackModel
from fig.api.smart import RuleRoute
from fig.collection.filter_parser import parse_filter
from fig.collection.filter_sql import TRACKS_WITH_STATS, compile_filter
from fig.db import Database
from fig.errors import ApiError
from fig.smart.rules import Rules, Sort, parse_rules
from fig.smart.sql import matching_ids
from fig.tracks import track_models

# Refused rules are answered as /api/smart answers them.
router = APIRouter(route_class=RuleRoute)


class Search(ApiModel):
    filter: StrictStr | None = None
    rules: Any = None  # parse_rules checks it, to say which term is wrong
    sort: Any = None  # and the sort
    limit: StrictInt = Field(ge=1, le=200)
    offset: StrictInt = Field(ge=0)


class Found(ApiModel):
    total: int  # before the limit
    tracks: list[TrackModel]


def _sort(raw: object) -> Sort | None:
    """A sort, checked as the sort of rules is."""
    return parse_rules({"match": "everything", "sort": raw}).sort


def _filtered(conn: sqlite3.Connection, profile_id: int, text: str, sort: Sort | None) -> list[int]:
    """The ids of the songs that are there and match the filter.

    Without a sort they go by album artist, album, disc, and track.
    """
    where, params = compile_filter(parse_filter(text), profile_id)
    # Every part of the text is fixed or from compile_filter, which binds the user's values.
    rows = conn.execute(
        f"SELECT t.id {TRACKS_WITH_STATS} WHERE t.missing_since IS NULL AND ({where})"
        " ORDER BY fold(t.effective_album_artist), fold(t.album), t.disc_no, t.track_no, t.id",
        [profile_id, *params],
    )
    ids = [row["id"] for row in rows]
    if sort is None:
        return ids
    kept = set(ids)
    everything = Rules("everything", (), sort, None)
    return [i for i in matching_ids(conn, everything, profile_id) if i in kept]


@router.post("/api/search")
def search(
    query: Search,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
) -> Found:
    if query.filter is not None and query.rules is not None:
        raise ApiError(400, "bad_request", "Give a filter or rules, not both")
    sort = None if query.sort is None else _sort(query.sort)
    rules = None if query.rules is None else parse_rules(query.rules)
    with db.read() as conn:
        if rules is None:
            ids = _filtered(conn, profile_id, query.filter or "", sort)
        else:
            if query.sort is not None:
                rules = replace(rules, sort=sort)
            # A random order stays the same for a day, so that pages fit together.
            day = int(time.time()) // 86_400
            ids = matching_ids(conn, rules, profile_id, seed=day)
        page = ids[query.offset : query.offset + query.limit]
        return Found(total=len(ids), tracks=track_models(conn, page, profile_id))
