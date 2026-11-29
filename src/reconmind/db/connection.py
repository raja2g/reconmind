"""SQLite connection handling and schema creation.

Purpose:
    Open the application database with safe settings and create the tables from
    ``schema.sql``. All other code gets its connection from here.

Concepts used (good interview topics):
    * SQLite pragmas: ``foreign_keys`` (off by default!), ``journal_mode=WAL``
      (readers do not block the writer), ``busy_timeout`` (wait instead of failing).
    * Transactions: all-or-nothing writes through a context manager.
    * Schema versioning with ``PRAGMA user_version``.
    * ``row_factory = sqlite3.Row``: read columns by name, not by position.

Finance example:
    An import writes 5,000 rows. If row 4,999 is bad, the transaction rolls back and
    the ledger copy is not left half-filled.

Used by:
    ``reconmind.db.seed``, ``reconmind.db.repo`` and every later service.
"""

from __future__ import annotations

import logging
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

SCHEMA_PATH = Path(__file__).with_name("schema.sql")
SCHEMA_VERSION = 3
IN_MEMORY = ":memory:"


class SchemaVersionError(RuntimeError):
    """Raised when the database was created by a newer version of the application."""


def connect(db_path: Path | str) -> sqlite3.Connection:
    """Open a SQLite connection with the application's standard settings.

    Args:
        db_path: File path of the database, or ``":memory:"`` for a throw-away one.
            Missing parent folders are created.

    Returns:
        An open connection with foreign keys enforced and rows readable by name.
    """
    target = str(db_path)
    if target != IN_MEMORY:
        Path(target).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(target, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    if target != IN_MEMORY:
        conn.execute("PRAGMA journal_mode = WAL")
    logger.debug("Opened database %s", target)
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """Run a block as one atomic unit: commit on success, roll back on any error.

    Args:
        conn: An open connection.

    Yields:
        The same connection, for convenience.

    Raises:
        Exception: Whatever the block raised, after the rollback.
    """
    try:
        yield conn
        conn.commit()
    except Exception as error:
        conn.rollback()
        logger.warning("Transaction rolled back: %s", error)
        logger.debug("Rollback details", exc_info=True)
        raise


def get_schema_version(conn: sqlite3.Connection) -> int:
    """Return the schema version stored in the database (0 for a new database)."""
    return int(conn.execute("PRAGMA user_version").fetchone()[0])


_EXCEPTION_TABLES_DROP_ORDER = ("exception_lines", "agent_runs", "exceptions")


def _migrate_before_schema(conn: sqlite3.Connection, existing: int) -> None:
    """Run one-off upgrade steps that must happen before the schema script.

    Version 3 widened the ``exceptions`` table, and SQLite cannot change a CHECK
    constraint in place. No code wrote to the exception tables before version 3, so they
    are dropped and recreated by the schema script, but only if they are empty.

    Args:
        conn: An open connection.
        existing: The schema version found in the database (0 for a new database).

    Raises:
        SchemaVersionError: If an old exception table already contains rows.
    """
    if not 0 < existing < 3:
        return
    for table in _EXCEPTION_TABLES_DROP_ORDER:  # fixed names, never user input
        if conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]:
            raise SchemaVersionError(
                f"Cannot upgrade to schema 3: table {table} already has rows. Export them first."
            )
    for table in _EXCEPTION_TABLES_DROP_ORDER:
        conn.execute(f"DROP TABLE IF EXISTS {table}")
    logger.info("Dropped empty exception tables for the version 3 upgrade")


def init_db(conn: sqlite3.Connection) -> None:
    """Create all tables and indexes if they do not exist yet.

    Safe to call on every start: the schema uses ``IF NOT EXISTS``.

    Args:
        conn: An open connection.

    Raises:
        SchemaVersionError: If the database is newer than this code understands.
    """
    existing = get_schema_version(conn)
    if existing > SCHEMA_VERSION:
        raise SchemaVersionError(
            f"Database schema version {existing} is newer than supported {SCHEMA_VERSION}"
        )
    _migrate_before_schema(conn, existing)
    conn.executescript(SCHEMA_PATH.read_text(encoding="utf-8"))
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
    conn.commit()
    if existing == 0:
        logger.info("Database schema created (version %d)", SCHEMA_VERSION)
    elif existing < SCHEMA_VERSION:
        logger.info("Database schema upgraded from version %d to %d", existing, SCHEMA_VERSION)
    else:
        logger.debug("Database schema already present (version %d)", existing)
