"""/api/library: the state of the library, and a scan on request."""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request

from fig.api.deps import get_db
from fig.api.models import ApiModel
from fig.db import Database
from fig.library.scans import LibraryStatus, library_status, request_scan

router = APIRouter()


class ScanErrorModel(ApiModel):
    path: str  # below the library root, and "" for the library itself
    message: str


class LastScanModel(ApiModel):
    finished_at: int
    added: int
    changed: int
    moved: int
    missing: int
    errors: list[ScanErrorModel]


class LibraryStatusModel(ApiModel):
    state: Literal["idle", "scanning", "unavailable"]
    track_count: int
    last_scan: LastScanModel | None


def _model(status: LibraryStatus) -> LibraryStatusModel:
    return LibraryStatusModel.model_validate(status, from_attributes=True)


@router.get("/api/library/status")
def read_status(request: Request, db: Annotated[Database, Depends(get_db)]) -> LibraryStatusModel:
    return _model(library_status(db, request.app.state.jobs))


@router.post("/api/library/scan", status_code=202)
def start_scan(request: Request, db: Annotated[Database, Depends(get_db)]) -> LibraryStatusModel:
    request_scan(request.app.state.jobs)
    return _model(library_status(db, request.app.state.jobs))
