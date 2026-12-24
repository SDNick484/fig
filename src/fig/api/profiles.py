"""/api/profiles: list, create, change, and delete profiles."""

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Path, Request, Response

from fig.api.deps import get_db
from fig.api.models import ProfileListModel, ProfileModel
from fig.db import Database
from fig.errors import ApiError
from fig.profiles import (
    create_profile,
    delete_profile,
    find_profile,
    profile_model,
    suggested_id,
    update_profile,
)

router = APIRouter()

# SQLite integers are 64 bit. A larger number names no profile.
ProfileId = Annotated[int, Path(ge=1, le=2**63 - 1)]
CREATE_FIELDS = frozenset({"name", "color"})
PATCH_FIELDS = frozenset({"name", "color", "settings", "email"})
Payload = Annotated[dict[str, Any], Body()]


def _only(payload: dict[str, Any], allowed: frozenset[str]) -> dict[str, Any]:
    for key in payload:
        if key not in allowed:
            raise ApiError(400, "bad_request", f"unknown field: {key}")
    return payload


@router.get("/api/profiles")
def list_profiles(request: Request, db: Annotated[Database, Depends(get_db)]) -> ProfileListModel:
    access_email = getattr(request.state, "access_email", None)
    with db.read() as conn:
        rows = conn.execute("SELECT id, name, color, settings FROM profiles ORDER BY id").fetchall()
        return ProfileListModel(
            profiles=[profile_model(row) for row in rows],
            suggested_id=suggested_id(conn, access_email),
        )


@router.post("/api/profiles", status_code=201)
def create(payload: Payload, db: Annotated[Database, Depends(get_db)]) -> ProfileModel:
    fields = _only(payload, CREATE_FIELDS)
    with db.write() as conn:
        new_id = create_profile(conn, name=fields.get("name"), color=fields.get("color"))
        return profile_model(find_profile(conn, new_id))


@router.patch("/api/profiles/{profile_id}")
def update(
    profile_id: ProfileId,
    request: Request,
    payload: Payload,
    db: Annotated[Database, Depends(get_db)],
) -> ProfileModel:
    fields = _only(payload, PATCH_FIELDS)
    if "email" in fields and getattr(request.state, "via_tunnel", False):
        raise ApiError(403, "forbidden", "The email can only be changed from home")
    with db.write() as conn:
        update_profile(conn, profile_id, fields)
        return profile_model(find_profile(conn, profile_id))


@router.delete("/api/profiles/{profile_id}", status_code=204)
def delete(
    profile_id: ProfileId,
    confirm: str,
    db: Annotated[Database, Depends(get_db)],
) -> Response:
    with db.write() as conn:
        delete_profile(conn, profile_id, confirm)
    return Response(status_code=204)
