"""GET /api/health."""

import logging
import os
import sqlite3
from pathlib import Path

from fastapi import APIRouter, Request, Response

from fig import __version__
from fig.db import Database

router = APIRouter()
log = logging.getLogger(__name__)


def _database_ok(db: Database) -> bool:
    try:
        with db.read() as conn:
            conn.execute("SELECT count(*) FROM schema_migrations").fetchone()
    except (sqlite3.Error, OSError):
        log.exception("the database failed the health check")
        return False
    return True


def _library_ok(music_dir: Path) -> bool:
    try:
        with os.scandir(music_dir) as entries:
            next(entries, None)
    except OSError:
        return False
    return True


@router.get("/api/health")
def health(request: Request, response: Response) -> dict[str, str]:
    """200 even without a library: only a database failure makes the server unhealthy."""
    database = _database_ok(request.app.state.db)
    if not database:
        response.status_code = 503
    return {
        "version": __version__,
        "database": "ok" if database else "error",
        "library": "ok" if _library_ok(request.app.state.settings.music_dir) else "unavailable",
    }
