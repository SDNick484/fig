"""GET /api/collection and /api/collection/track-ids."""

import json
from typing import Annotated

from fastapi import APIRouter, Depends

from fig.api.deps import get_db, require_profile
from fig.api.models import ApiModel
from fig.api.tracks import TrackList
from fig.collection.browse import GROUPS, MOST_LEVELS, browse, track_ids
from fig.db import Database
from fig.errors import ApiError
from fig.tracks import track_models

router = APIRouter()


class CollectionNode(ApiModel):
    key: str
    label: str
    divider: str
    track_count: int
    cover_track_id: int | None


class CollectionNodes(ApiModel):
    nodes: list[CollectionNode]


class TrackIds(ApiModel):
    ids: list[int]


def _group(group: str) -> list[str]:
    levels = group.split(",")
    if not (
        len(levels) <= MOST_LEVELS and len(set(levels)) == len(levels) and GROUPS.issuperset(levels)
    ):
        raise ApiError(400, "bad_group", "group must be one to three different levels")
    return levels


def _path(path: str, most: int) -> list[str]:
    try:
        keys = json.loads(path)
    except (ValueError, RecursionError):
        keys = None
    if not (
        isinstance(keys, list) and len(keys) <= most and all(isinstance(key, str) for key in keys)
    ):
        raise ApiError(400, "bad_path", "path must be a JSON list of keys, one per level")
    return keys


@router.get("/api/collection")
def collection(
    group: str,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
    path: str = "[]",
    filter: str = "",
) -> CollectionNodes | TrackList:
    levels = _group(group)
    keys = _path(path, len(levels))
    with db.read() as conn:
        if len(keys) == len(levels):
            ids = track_ids(conn, levels, keys, filter, profile_id)
            return TrackList(tracks=track_models(conn, ids, profile_id))
        return CollectionNodes(
            nodes=[
                CollectionNode(
                    key=node.key,
                    label=node.label,
                    divider=node.divider,
                    track_count=len(node.rows),
                    cover_track_id=node.cover_track_id(),
                )
                for node in browse(conn, levels, keys, filter, profile_id)
            ]
        )


@router.get("/api/collection/track-ids")
def collection_track_ids(
    group: str,
    profile_id: Annotated[int, Depends(require_profile)],
    db: Annotated[Database, Depends(get_db)],
    path: str = "[]",
    filter: str = "",
) -> TrackIds:
    levels = _group(group)
    keys = _path(path, len(levels))
    with db.read() as conn:
        return TrackIds(ids=track_ids(conn, levels, keys, filter, profile_id))
