"""SQLite access and migrations.

Every connection is new and short lived, so a Database can be shared between
threads and passed to another process.
"""

import re
import sqlite3
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from fig.text import register_functions

MIGRATIONS = Path(__file__).parent / "migrations"
_MIGRATION_NAME = re.compile(r"(\d{4})_\w+\.sql")


class Database:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)

    def connect(self) -> sqlite3.Connection:
        """Open a connection in autocommit mode. Prefer read() and write()."""
        conn = sqlite3.connect(
            self.path, timeout=5.0, isolation_level=None, check_same_thread=False
        )
        try:
            conn.row_factory = sqlite3.Row
            register_functions(conn)
            conn.execute("PRAGMA busy_timeout = 5000")
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA foreign_keys = ON")
        except BaseException:
            conn.close()
            raise
        return conn

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        """A consistent view of the database that refuses to change it."""
        with closing(self.connect()) as conn:
            conn.execute("PRAGMA query_only = ON")
            conn.execute("BEGIN")
            yield conn

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """One transaction, holding the write lock from the start."""
        with closing(self.connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            # Closing without a commit rolls back.
            yield conn
            conn.execute("COMMIT")


def _migration_files(directory: Path) -> list[Path]:
    numbers: dict[str, str] = {}
    for file in sorted(directory.glob("*.sql")):
        match = _MIGRATION_NAME.fullmatch(file.name)
        if match is None:
            raise ValueError(f"migration {file.name} is not named NNNN_name.sql")
        if match[1] in numbers:
            raise ValueError(f"two migrations are numbered {match[1]}")
        numbers[match[1]] = file.name
    return [directory / name for name in numbers.values()]


def _backup(db: Database) -> None:
    """Copy the database to <name>.bak, replacing an older copy only on success."""
    target = db.path.with_name(db.path.name + ".bak")
    partial = target.with_name(target.name + ".tmp")
    partial.unlink(missing_ok=True)
    with closing(db.connect()) as source, closing(sqlite3.connect(partial)) as copy:
        source.backup(copy)
    partial.replace(target)


def migrate(db: Database, directory: Path = MIGRATIONS) -> list[str]:
    """Apply every unapplied migration in number order, and return their names.

    Each runs in its own transaction, so a file must not BEGIN or COMMIT.
    """
    files = _migration_files(directory)
    existed = db.path.is_file() and db.path.stat().st_size > 0
    with db.write() as conn:
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations"
            " (name TEXT PRIMARY KEY, applied_at INTEGER NOT NULL)"
        )
    with db.read() as conn:
        done = {row["name"] for row in conn.execute("SELECT name FROM schema_migrations")}
    pending = [file for file in files if file.name not in done]
    if pending and existed:
        _backup(db)
    for file in pending:
        with closing(db.connect()) as conn:
            # executescript leaves the transaction open for the record below.
            conn.executescript("BEGIN IMMEDIATE;\n" + file.read_text(encoding="utf-8"))
            conn.execute(
                "INSERT INTO schema_migrations (name, applied_at) VALUES (?, ?)",
                (file.name, int(time.time())),
            )
            conn.execute("COMMIT")
    return [file.name for file in pending]
