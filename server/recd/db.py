"""SQLite connection handling and schema setup."""

import sqlite3
import uuid
from contextlib import contextmanager
from importlib.resources import files
from pathlib import Path

SCHEMA_VERSION = 1


class SchemaError(RuntimeError):
    pass


def connect(path: str | Path, *, readonly: bool = False) -> sqlite3.Connection:
    """Open the database. Transactions are explicit (see `transaction`)."""
    conn = sqlite3.connect(path, timeout=10, autocommit=True)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    if readonly:
        conn.execute("PRAGMA query_only = ON")
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection, *, commit: bool = True):
    """BEGIN IMMEDIATE ... COMMIT, or ROLLBACK on error or when commit=False (dry runs)."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT" if commit else "ROLLBACK")


@contextmanager
def snapshot(conn: sqlite3.Connection):
    """A read transaction, so several SELECTs see the same data even if an import commits meanwhile."""
    conn.execute("BEGIN")
    try:
        yield conn
    finally:
        conn.execute("COMMIT")


def init_db(path: str | Path) -> bool:
    """Create the database if it's new. Returns True if it was created."""
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    conn = connect(path)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return False
        if version > SCHEMA_VERSION:
            raise SchemaError(f"{path} has schema version {version}; this build only knows up to {SCHEMA_VERSION}")
        # version 0: a new, empty file. Later versions will add migrations here.
        conn.execute("PRAGMA journal_mode = WAL")
        schema = files("recd").joinpath("schema.sql").read_text()
        with transaction(conn):
            for stmt in _statements(schema):
                conn.execute(stmt)
            conn.execute("INSERT INTO meta (key, value) VALUES ('db_id', ?), ('data_version', '0')", (uuid.uuid4().hex,))
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        return True
    finally:
        conn.close()


def check_db(path: str | Path) -> None:
    """Raise SchemaError unless the database exists and is at the current schema version."""
    if not Path(path).exists():
        raise SchemaError(f"no database at {path}; run `recd init-db`")
    conn = connect(path, readonly=True)
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()
    if version != SCHEMA_VERSION:
        raise SchemaError(f"{path} has schema version {version}, expected {SCHEMA_VERSION}; run `recd init-db`")


def _statements(script: str):
    """Split schema.sql into statements so they can run inside one transaction."""
    buf = ""
    for line in script.splitlines(keepends=True):
        if line.lstrip().startswith("--"):
            continue
        buf += line
        if sqlite3.complete_statement(buf):
            yield buf.strip()
            buf = ""
    if buf.strip():
        raise SchemaError("schema.sql ends with an incomplete statement")
