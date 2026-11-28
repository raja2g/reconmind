"""Import one file: read, validate and store every row in a single transaction.

Purpose:
    The one entry point the UI and scripts call to bring a SAP export into the
    database. It guarantees all-or-nothing storage and keeps a record of every attempt.

Concepts used (good interview topics):
    * Unit of work: all rows of a file are written in one transaction; if anything
      fails, nothing is kept.
    * Audit of attempts: rejected and failed imports still leave a batch record, so
      you can answer "what happened to the file I uploaded on Friday?".
    * Return a result object for expected outcomes (rejected file) and raise
      exceptions for unexpected ones (unreadable file, database error).
    * File hashing (SHA-256) to identify the exact bytes that were imported.

Finance example:
    A 5,000-row dump with one unparseable amount on row 4,812 is rejected whole; the
    batch record says "Row 4812: Amount in Local Currency: ..." and the ledger copy is
    unchanged.

Day 3 scope:
    Every row is stored as new. Repeat detection (same row imported again), status
    history and the audit trail are added on Day 4.

Used by:
    ``scripts/import_file.py`` now; the Streamlit upload page later.
"""

from __future__ import annotations

import hashlib
import json
import logging
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from reconmind.db.connection import transaction
from reconmind.ingest.fingerprint import fingerprints_for
from reconmind.ingest.readers import file_type_of, read_table
from reconmind.ingest.validate import (
    STATUS_CLEARED,
    STATUS_HELD,
    STATUS_OPEN,
    STATUS_OUT_OF_SCOPE,
    ImportRow,
    load_import_config,
    validate_table,
)

logger = logging.getLogger(__name__)

STATUS_COMPLETED = "COMPLETED"
STATUS_REJECTED = "REJECTED"
STATUS_FAILED = "FAILED"
_ERROR_TEXT_LIMIT = 4000


@dataclass
class ImportResult:
    """What happened to one imported file.

    Attributes:
        batch_id: Id of the import_batches record.
        status: COMPLETED or REJECTED.
        file_name: Name of the file.
        file_type: "csv" or "xlsx".
        sha256: Hash of the file bytes.
        counts: rows_read, rows_stored, rows_open, rows_cleared, rows_held,
            rows_out_of_scope, rows_repeat.
        errors: Row-level error messages (at most 50).
        total_errors: Number of problems found.
        rows_skipped: Blank and total rows that were ignored.
    """

    batch_id: int
    status: str
    file_name: str
    file_type: str
    sha256: str
    counts: dict[str, int] = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    total_errors: int = 0
    rows_skipped: int = 0


def file_sha256(path: Path) -> str:
    """Return the SHA-256 hash of a file's bytes.

    Args:
        path: File to hash.

    Returns:
        The hexadecimal digest.
    """
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def count_rows(rows: list[ImportRow]) -> dict[str, int]:
    """Compute the batch counters for validated rows.

    Args:
        rows: Validated rows of one file.

    Returns:
        Counters keyed like the import_batches columns.
    """
    by_status = Counter(r.effective_status for r in rows)
    return {
        "rows_read": len(rows),
        "rows_stored": len(rows),
        "rows_open": by_status[STATUS_OPEN],
        "rows_cleared": by_status[STATUS_CLEARED],
        "rows_held": by_status[STATUS_HELD],
        "rows_out_of_scope": by_status[STATUS_OUT_OF_SCOPE],
        "rows_repeat": 0,
    }


def _record_batch_without_rows(
    conn: sqlite3.Connection, path: Path, file_type: str, sha: str, status: str, errors: list[str]
) -> int:
    """Insert a batch record that stores no transactions (rejected or failed import)."""
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO import_batches (file_name, file_type, file_sha256, status, errors) "
            "VALUES (?, ?, ?, ?, ?)",
            (path.name, file_type, sha, status, "\n".join(errors)[:_ERROR_TEXT_LIMIT]),
        )
    return int(cursor.lastrowid)


def import_file(conn: sqlite3.Connection, path: Path) -> ImportResult:
    """Import one CSV or Excel file.

    Steps: read the file, validate every row against the configuration, then store all
    rows and the batch record in one transaction. A file with any invalid row is
    rejected: no transactions are stored, but a REJECTED batch record is kept.

    Args:
        conn: An open connection whose configuration has been seeded.
        path: File to import.

    Returns:
        The import result. ``status`` is COMPLETED or REJECTED.

    Raises:
        reconmind.ingest.readers.ReaderError: If the file is missing, empty or unreadable.
        reconmind.db.repo.ConfigLookupError: If the configuration has not been seeded.
        Exception: Any database error; the transaction is rolled back and a FAILED
            batch record is written before the error is re-raised.
    """
    file_type = file_type_of(path)
    table = read_table(path)  # raises ReaderError first if the file is missing or unreadable
    sha = file_sha256(path)
    config = load_import_config(conn)
    validation = validate_table(table, config)

    if not validation.ok:
        batch_id = _record_batch_without_rows(
            conn, path, file_type, sha, STATUS_REJECTED, validation.errors
        )
        logger.warning(
            "Import of %s rejected: %d problems (batch %d)",
            path.name, validation.total_errors, batch_id,
        )
        return ImportResult(
            batch_id=batch_id, status=STATUS_REJECTED, file_name=path.name,
            file_type=file_type, sha256=sha, errors=validation.errors,
            total_errors=validation.total_errors, rows_skipped=validation.rows_skipped,
        )

    counts = count_rows(validation.rows)
    try:
        with transaction(conn):
            batch_id = _insert_batch(conn, path, file_type, sha, counts)
            _insert_rows(conn, batch_id, validation.rows)
    except Exception as error:
        _record_batch_without_rows(conn, path, file_type, sha, STATUS_FAILED, [str(error)])
        logger.exception("Import of %s failed and was rolled back", path.name)
        raise
    logger.info("Imported %s as batch %d: %s", path.name, batch_id, counts)
    return ImportResult(
        batch_id=batch_id, status=STATUS_COMPLETED, file_name=path.name, file_type=file_type,
        sha256=sha, counts=counts, rows_skipped=validation.rows_skipped,
    )


def _insert_batch(
    conn: sqlite3.Connection, path: Path, file_type: str, sha: str, counts: dict[str, int]
) -> int:
    """Insert the COMPLETED batch record and return its id."""
    cursor = conn.execute(
        "INSERT INTO import_batches (file_name, file_type, file_sha256, rows_read, rows_stored, "
        "rows_open, rows_cleared, rows_held, rows_repeat, rows_out_of_scope, status) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            path.name, file_type, sha, counts["rows_read"], counts["rows_stored"],
            counts["rows_open"], counts["rows_cleared"], counts["rows_held"],
            counts["rows_repeat"], counts["rows_out_of_scope"], STATUS_COMPLETED,
        ),
    )
    return int(cursor.lastrowid)


def _insert_rows(conn: sqlite3.Connection, batch_id: int, rows: list[ImportRow]) -> None:
    """Insert all validated rows of a batch with their fingerprints."""
    keys = fingerprints_for(rows)
    conn.executemany(
        "INSERT INTO transactions (batch_id, row_no, fingerprint, occurrence, is_repeat, "
        "company_code, gl_account, document_number, document_type, role, posting_date, "
        "posting_period, assignment, text, currency, amount_column, amount_minor, "
        "currency_exponent, source_reason_code, effective_status, cleared_by, raw_json) "
        "VALUES (?, ?, ?, ?, 0, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [
            (
                batch_id, r.row_no, fingerprint, occurrence, r.company_code, r.gl_account,
                r.document_number, r.document_type, r.role, r.posting_date.isoformat(),
                r.posting_period, r.assignment, r.text, r.currency, r.amount_column,
                r.amount_minor, r.currency_exponent, r.source_reason_code, r.effective_status,
                r.cleared_by, json.dumps(r.raw, sort_keys=True, ensure_ascii=False),
            )
            for r, (fingerprint, occurrence) in zip(rows, keys, strict=True)
        ],
    )
