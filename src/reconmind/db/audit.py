"""Append-only audit trail.

Purpose:
    Record who did what and when, in a table that nobody (not even this application)
    can edit or delete. Every important action writes one event.

Concepts used (good interview topics):
    * Append-only audit log enforced by the database: SQLite triggers abort any
      UPDATE or DELETE on ``audit_events``, so tampering needs a deliberate schema
      change, not just a bug.
    * Correlation ID: events carry the ID from ``logging_setup``, so one case can be
      followed through the log file and the audit table with the same key.
    * Write the audit row in the same transaction as the change it describes, so the
      data and its evidence either both exist or neither does.

Finance example:
    "Batch 7 imported 65 rows, 8 repeats, 1 original cleared by source" is stored with
    the batch id, the file hash and the time, and can never be edited afterwards.

Used by:
    ``reconmind.ingest.store`` now; approvals, the agent and reconciliation later.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from typing import Any

from reconmind.logging_setup import get_correlation_id

logger = logging.getLogger(__name__)

IMPORT_COMPLETED = "IMPORT_COMPLETED"
IMPORT_REJECTED = "IMPORT_REJECTED"
IMPORT_FAILED = "IMPORT_FAILED"

ACTOR_SYSTEM = "SYSTEM"


def log_event(
    conn: sqlite3.Connection,
    event_type: str,
    actor_type: str,
    actor: str,
    details: dict[str, Any] | None = None,
    correlation_id: str | None = None,
) -> int:
    """Append one audit event.

    This does not commit. Call it inside the same ``transaction`` as the change it
    describes.

    Args:
        conn: An open connection.
        event_type: Short event name, for example ``IMPORT_COMPLETED``.
        actor_type: SYSTEM, RULE_ENGINE, AGENT or SME (the database enforces this list).
        actor: Name or e-mail of the actor.
        details: Extra facts, stored as JSON.
        correlation_id: Case id. Defaults to the one active in the current context.

    Returns:
        The id of the new audit row.
    """
    cursor = conn.execute(
        "INSERT INTO audit_events (correlation_id, event_type, actor_type, actor, details_json) "
        "VALUES (?, ?, ?, ?, ?)",
        (
            correlation_id or get_correlation_id(),
            event_type,
            actor_type,
            actor,
            json.dumps(details or {}, sort_keys=True, default=str),
        ),
    )
    logger.debug("Audit event %s by %s/%s", event_type, actor_type, actor)
    return int(cursor.lastrowid)


def get_events(
    conn: sqlite3.Connection,
    correlation_id: str | None = None,
    event_type: str | None = None,
    limit: int = 100,
) -> list[sqlite3.Row]:
    """Read audit events, newest first.

    Args:
        conn: An open connection.
        correlation_id: Only events of this case.
        event_type: Only events of this type.
        limit: Maximum number of rows.

    Returns:
        Matching rows.
    """
    clauses, params = [], []
    if correlation_id is not None:
        clauses.append("correlation_id = ?")
        params.append(correlation_id)
    if event_type is not None:
        clauses.append("event_type = ?")
        params.append(event_type)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""  # fixed text, values bound below
    return conn.execute(
        f"SELECT * FROM audit_events {where} ORDER BY id DESC LIMIT ?", (*params, limit)
    ).fetchall()
