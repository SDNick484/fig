import sqlite3
from pathlib import Path

import pytest

from fig.db import Database, migrate


@pytest.fixture
def migrations(tmp_path: Path) -> Path:
    folder = tmp_path / "migrations"
    folder.mkdir()
    return folder


@pytest.fixture
def database(tmp_path: Path) -> Database:
    return Database(tmp_path / "data" / "fig.db")


def tables(database: Database) -> set[str]:
    with database.read() as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        return {row["name"] for row in rows}


def applied(database: Database) -> list[str]:
    with database.read() as conn:
        rows = conn.execute("SELECT name FROM schema_migrations ORDER BY rowid")
        return [row["name"] for row in rows]


def test_applies_in_number_order_once(database: Database, migrations: Path) -> None:
    (migrations / "0002_b.sql").write_text("INSERT INTO a VALUES (2);")
    (migrations / "0001_a.sql").write_text(
        "-- a comment; with a semicolon\nCREATE TABLE a (x);\nINSERT INTO a VALUES (';');\n"
    )
    (migrations / "0010_c.sql").write_text("INSERT INTO a VALUES (10)")
    names = migrate(database, migrations)
    assert names == ["0001_a.sql", "0002_b.sql", "0010_c.sql"]
    assert migrate(database, migrations) == []
    assert applied(database) == names
    with database.read() as conn:
        assert [row["x"] for row in conn.execute("SELECT x FROM a")] == [";", 2, 10]


def test_applies_a_number_below_the_latest(database: Database, migrations: Path) -> None:
    (migrations / "0001_a.sql").write_text("CREATE TABLE a (x);")
    (migrations / "0008_h.sql").write_text("CREATE TABLE h (x);")
    migrate(database, migrations)
    (migrations / "0005_e.sql").write_text("CREATE TABLE e (x);")
    assert migrate(database, migrations) == ["0005_e.sql"]
    assert {"a", "e", "h"} <= tables(database)


def test_backup_before_changing_an_existing_database(database: Database, migrations: Path) -> None:
    backup = database.path.with_name("fig.db.bak")
    (migrations / "0001_a.sql").write_text("CREATE TABLE a (x);")
    migrate(database, migrations)
    assert not backup.exists()  # there was nothing to keep
    with database.write() as conn:
        conn.execute("INSERT INTO a VALUES ('kept')")
    migrate(database, migrations)
    assert not backup.exists()  # nothing was pending

    (migrations / "0002_b.sql").write_text("DELETE FROM a;")
    migrate(database, migrations)
    copy = sqlite3.connect(backup)
    assert copy.execute("SELECT x FROM a").fetchall() == [("kept",)]
    assert copy.execute("SELECT name FROM schema_migrations").fetchall() == [("0001_a.sql",)]
    copy.close()


@pytest.mark.parametrize(
    "bad",
    [
        "CREATE TABLE c (x); INSERT INTO nowhere VALUES (1);",
        "CREATE TABLE c (x); this is not SQL;",
        "CREATE TABLE c (x); CREATE TABLE d (",
    ],
)
def test_a_failing_migration_rolls_back(database: Database, migrations: Path, bad: str) -> None:
    (migrations / "0001_a.sql").write_text("CREATE TABLE a (x);")
    (migrations / "0002_b.sql").write_text(bad)
    with pytest.raises(sqlite3.Error):
        migrate(database, migrations)
    assert applied(database) == ["0001_a.sql"]
    assert "c" not in tables(database)
    (migrations / "0002_b.sql").write_text("CREATE TABLE c (x);")
    assert migrate(database, migrations) == ["0002_b.sql"]


@pytest.mark.parametrize("name", ["1_short.sql", "0001-dash.sql"])
def test_refuses_a_misnamed_migration(database: Database, migrations: Path, name: str) -> None:
    (migrations / name).write_text("CREATE TABLE a (x);")
    with pytest.raises(ValueError, match=name):
        migrate(database, migrations)


def test_refuses_a_repeated_number(database: Database, migrations: Path) -> None:
    (migrations / "0001_a.sql").write_text("CREATE TABLE a (x);")
    (migrations / "0001_b.sql").write_text("CREATE TABLE b (x);")
    with pytest.raises(ValueError, match="0001"):
        migrate(database, migrations)


def test_the_shipped_migrations_apply(database: Database) -> None:
    migrate(database)
    assert migrate(database) == []


def test_connection_settings(database: Database) -> None:
    for open_connection in (database.read, database.write):
        with open_connection() as conn:
            assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
            assert conn.execute("PRAGMA foreign_keys").fetchone()[0] == 1
            assert conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
            assert conn.row_factory is sqlite3.Row


def test_read_cannot_write_and_sees_one_snapshot(database: Database) -> None:
    with database.write() as conn:
        conn.execute("CREATE TABLE a (x)")
    with database.read() as reader:
        assert reader.execute("SELECT count(*) FROM a").fetchone()[0] == 0
        with database.write() as writer:
            writer.execute("INSERT INTO a VALUES (1)")
        assert reader.execute("SELECT count(*) FROM a").fetchone()[0] == 0
        with pytest.raises(sqlite3.OperationalError):
            reader.execute("INSERT INTO a VALUES (2)")


def test_write_takes_the_lock_at_once_and_commits_or_rolls_back(database: Database) -> None:
    with database.write() as conn:
        conn.execute("CREATE TABLE a (x)")
        other = sqlite3.connect(database.path, timeout=0, isolation_level=None)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            other.execute("BEGIN IMMEDIATE")
        other.close()

    def fail() -> None:
        with database.write() as conn:
            conn.execute("INSERT INTO a VALUES (1)")
            raise RuntimeError

    with pytest.raises(RuntimeError):
        fail()
    with database.read() as conn:
        assert conn.execute("SELECT count(*) FROM a").fetchone()[0] == 0
