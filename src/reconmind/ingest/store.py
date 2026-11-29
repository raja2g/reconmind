"""Import one file: read, validate and store every row in a single transaction.

Purpose:
    The one entry point the UI and scripts call to bring a SAP export into the
    database. It guarantees all-or-nothing storage, recognises rows that were imported
    before, and keeps a record of every attempt.

Concepts used (good interview topics):
    * Unit of work: all rows, history and the audit event of a file are written in one
      transaction; if anything fails, nothing is kept.
    * Idempotent imports: a row already stored is recognised by its fingerprint. Under
      the default policy it is stored again (so counts rise and nothing is lost) but
      flagged as a repeat and excluded from reconciliation, so nothing is counted twice.
    * Cleared stays cleared: a repeat inherits the status of the original. A repeat that
      SAP now shows as CLR also clears an original that was still OPEN.
    * Audit of attempts: rejected and failed imports still leave a batch record and an
      audit event, so you can answer "what happened to the file I uploaded on Friday?".
    * Return a result object for expected outcomes (rejected file) and raise
      exceptions for unexpected ones (unreadable file, database error).

Finance example:
    Monday's dump is imported. Tuesday's dump contains Monday's rows again plus 5 new
    ones: 5 rows are new, the rest are flagged as repeats, any invoice that was cleared
    locally stays cleared, and the audit trail shows both imports.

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

from reconmind.db import repo
from reconmind.db.audit import (
    ACTOR_SYSTEM,
    IMPORT_COMPLETED,
    IMPORT_FAILED,
    IMPORT_REJECTED,
    log_event,
)
from reconmind.db.connection import transaction
from reconmind.db.history import record_status_change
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

POLICY_FLAG_AND_EXCLUDE = "flag_and_exclude"
POLICY_TREAT_AS_NEW = "treat_as_new"
DUPLICATE_POLICIES = (POLICY_FLAG_AND_EXCLUDE, POLICY_TREAT_AS_NEW)

IMPORT_ACTOR = "import"
_ERROR_TEXT_LIMIT = 4000
_LOOKUP_CHUNK = 500  # SQLite limits the number of ? placeholders in one statement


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
            rows_out_of_scope (these five describe the file as SAP sent it), rows_repeat,
            rows_new and originals_cleared_by_source.
        errors: Row-level error messages (at most 50).
        total_errors: Number of problems found.
        rows_skipped: Blank and total rows that were ignored.
        same_file_as_batch: Id of an earlier completed batch with identical file bytes,
            or None. The import still happens; this lets the UI show a notice.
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
    same_file_as_batch: int | None = None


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
    """Compute the file counters (the status of each row as SAP sent it).

    Args:
        rows: Validated rows of one file.

    Returns:
        Counters keyed like the import_batches columns. ``rows_repeat`` is filled later.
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


def _find_originals(conn: sqlite3.Connection, fingerprints: list[str]) -> dict[str, sqlite3.Row]:
    """Find the first stored non-repeat row for each fingerprint.

    Args:
        conn: An open connection.
        fingerprints: Fingerprints of the rows about to be stored.

    Returns:
        Mapping of fingerprint to the original row (id, effective_status, cleared_by).
    """
    found: dict[str, sqlite3.Row] = {}
    for start in range(0, len(fingerprints), _LOOKUP_CHUNK):
        chunk = fingerprints[start : start + _LOOKUP_CHUNK]
        marks = ",".join("?" * len(chunk))  # only placeholders are formatted in, never values
        rows = conn.execute(
            "SELECT t.id, t.fingerprint, t.effective_status, t.cleared_by FROM transactions t "
            "JOIN (SELECT fingerprint, MIN(id) AS first_id FROM transactions "
            f"WHERE is_repeat = 0 AND fingerprint IN ({marks}) GROUP BY fingerprint) m "
            "ON t.id = m.first_id",
            chunk,
        ).fetchall()
        for row in rows:
            found[row["fingerprint"]] = row
    return found


def _find_same_file(conn: sqlite3.Connection, sha: str) -> int | None:
    """Return the id of an earlier completed batch with the same file hash, if any."""
    row = conn.execute(
        "SELECT MIN(id) FROM import_batches WHERE file_sha256 = ? AND status = ?",
        (sha, STATUS_COMPLETED),
    ).fetchone()
    return None if row[0] is None else int(row[0])


def _record_batch_without_rows(
    conn: sqlite3.Connection,
    path: Path,
    file_type: str,
    sha: str,
    status: str,
    errors: list[str],
    total_errors: int,
) -> int:
    """Insert a batch record and audit event for a rejected or failed import."""
    event = IMPORT_REJECTED if status == STATUS_REJECTED else IMPORT_FAILED
    with transaction(conn):
        cursor = conn.execute(
            "INSERT INTO import_batches (file_name, file_type, file_sha256, status, errors) "
            "VALUES (?, ?, ?, ?, ?)",
            (path.name, file_type, sha, status, "\n".join(errors)[:_ERROR_TEXT_LIMIT]),
        )
        batch_id = int(cursor.lastrowid)
        log_event(
            conn, event, ACTOR_SYSTEM, IMPORT_ACTOR,
            {"batch_id": batch_id, "file": path.name, "sha256": sha,
             "total_errors": total_errors, "first_error": errors[0] if errors else ""},
        )
    return batch_id


def import_file(conn: sqlite3.Connection, path: Path) -> ImportResult:
    """Import one CSV or Excel file.

    Steps: read the file, validate every row against the configuration, recognise rows
    stored before, then write the batch, rows, status history and audit event in one
    transaction. A file with any invalid row is rejected: no transactions are stored,
    but a REJECTED batch record and audit event are kept.

    Args:
        conn: An open connection whose configuration has been seeded.
        path: File to import.

    Returns:
        The import result. ``status`` is COMPLETED or REJECTED.

    Raises:
        reconmind.ingest.readers.ReaderError: If the file is missing, empty or unreadable.
        reconmind.db.repo.ConfigLookupError: If the configuration has not been seeded or
            ``duplicate_policy`` has an unknown value.
        Exception: Any database error; the transaction is rolled back and a FAILED
            batch record is written before the error is re-raised.
    """
    file_type = file_type_of(path)
    table = read_table(path)  # raises ReaderError first if the file is missing or unreadable
    sha = file_sha256(path)
    config = load_import_config(conn)
    policy = repo.get_param(conn, "duplicate_policy")
    if policy not in DUPLICATE_POLICIES:
        raise repo.ConfigLookupError(
            f"duplicate_policy must be one of {DUPLICATE_POLICIES}, got {policy!r}"
        )
    validation = validate_table(table, config)

    if not validation.ok:
        batch_id = _record_batch_without_rows(
            conn, path, file_type, sha, STATUS_REJECTED, validation.errors,
            validation.total_errors,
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

    rows = validation.rows
    keys = fingerprints_for(rows)
    same_file = _find_same_file(conn, sha)
    if same_file is not None:
        logger.info("%s has the same content as batch %d", path.name, same_file)

    try:
        originals = (
            {} if policy == POLICY_TREAT_AS_NEW
            else _find_originals(conn, [fingerprint for fingerprint, _ in keys])
        )
        counts = count_rows(rows)
        counts["rows_repeat"] = sum(1 for fingerprint, _ in keys if fingerprint in originals)
        counts["rows_new"] = counts["rows_stored"] - counts["rows_repeat"]
        with transaction(conn):
            batch_id = _insert_batch(conn, path, file_type, sha, counts)
            counts["originals_cleared_by_source"] = _insert_rows(
                conn, batch_id, path.name, rows, keys, originals
            )
            log_event(
                conn, IMPORT_COMPLETED, ACTOR_SYSTEM, IMPORT_ACTOR,
                {"batch_id": batch_id, "file": path.name, "sha256": sha,
                 "same_file_as_batch": same_file, "policy": policy, **counts},
            )
    except Exception as error:
        _record_batch_without_rows(
            conn, path, file_type, sha, STATUS_FAILED, [str(error)], 1
        )
        logger.exception("Import of %s failed and was rolled back", path.name)
        raise
    logger.info("Imported %s as batch %d: %s", path.name, batch_id, counts)
    return ImportResult(
        batch_id=batch_id, status=STATUS_COMPLETED, file_name=path.name, file_type=file_type,
        sha256=sha, counts=counts, rows_skipped=validation.rows_skipped,
        same_file_as_batch=same_file,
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


def _insert_rows(
    conn: sqlite3.Connection,
    batch_id: int,
    file_name: str,
    rows: list[ImportRow],
    keys: list[tuple[str, int]],
    originals: dict[str, sqlite3.Row],
) -> int:
    """Insert all rows of a batch with fingerprints, repeat flags and status history.

    A repeat row is stored with the status of its original, so a cleared row never
    reopens. If SAP now shows a repeat as cleared (CLR) and the original is still OPEN,
    the original is cleared too (HELD originals stay held until the SME decides).

    Args:
        conn: An open connection inside a transaction.
        batch_id: Id of the batch record.
        file_name: Name of the file (used in history reasons).
        rows: Validated rows.
        keys: (fingerprint, occurrence) per row.
        originals: Originals found for the repeat rows, by fingerprint.

    Returns:
        The number of originals that were cleared because SAP now shows them as CLR.
    """
    cleared_originals = 0
    for row, (fingerprint, occurrence) in zip(rows, keys, strict=True):
        original = originals.get(fingerprint)
        status, cleared_by = row.effective_status, row.cleared_by
        repeat_of = None
        reason = f"Imported from {file_name} (batch {batch_id})"
        if original is not None:
            repeat_of = int(original["id"])
            status, cleared_by = original["effective_status"], original["cleared_by"]
            if row.effective_status == STATUS_CLEARED and status == STATUS_OPEN:
                conn.execute(
                    "UPDATE transactions SET effective_status = ?, cleared_by = 'SOURCE' "
                    "WHERE id = ?",
                    (STATUS_CLEARED, repeat_of),
                )
                record_status_change(
                    conn, repeat_of, STATUS_OPEN, STATUS_CLEARED,
                    f"Cleared in SAP (CLR), seen in batch {batch_id}", IMPORT_ACTOR,
                )
                status, cleared_by = STATUS_CLEARED, "SOURCE"
                cleared_originals += 1
            reason = (f"Imported from {file_name} (batch {batch_id}) as a repeat of "
                      f"transaction {repeat_of}; kept status {status}")
        cursor = conn.execute(
            "INSERT INTO transactions (batch_id, row_no, fingerprint, occurrence, is_repeat, "
            "repeat_of_id, company_code, gl_account, document_number, document_type, role, "
            "posting_date, posting_period, assignment, text, currency, amount_column, "
            "amount_minor, currency_exponent, source_reason_code, effective_status, cleared_by, "
            "raw_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                batch_id, row.row_no, fingerprint, occurrence, 0 if repeat_of is None else 1,
                repeat_of, row.company_code, row.gl_account, row.document_number,
                row.document_type, row.role, row.posting_date.isoformat(), row.posting_period,
                row.assignment, row.text, row.currency, row.amount_column, row.amount_minor,
                row.currency_exponent, row.source_reason_code, status, cleared_by,
                json.dumps(row.raw, sort_keys=True, ensure_ascii=False),
            ),
        )
        record_status_change(conn, int(cursor.lastrowid), None, status, reason, IMPORT_ACTOR)
    return cleared_originals
