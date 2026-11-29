"""Status history of transactions.

Purpose:
    Every change of a transaction's effective status (OPEN, CLEARED, HELD, ...) is
    written as a row, with the actor and the reason. The current status lives on the
    transaction; the history explains how it got there.

Concepts used:
    * Event-style history next to current state: cheap to read, complete to audit.
    * Append-only: the table is protected by database triggers (see schema.sql).

Finance example:
    "Transaction 4711: OPEN -> CLEARED by SOURCE: cleared in SAP, seen in batch 3."

Used by:
    ``reconmind.ingest.store`` now; reconciliation and the SME approvals later.
"""

from __future__ import annotations

import logging
import sqlite3

logger = logging.getLogger(__name__)


def record_status_change(
    conn: sqlite3.Connection,
    transaction_id: int,
    from_status: str | None,
    to_status: str,
    reason: str,
    actor: str = "system",
) -> None:
    """Append a status change to the history of a transaction.

    This does not commit. Call it inside the same ``transaction`` as the change.

    Args:
        conn: An open connection.
        transaction_id: Id of the transaction.
        from_status: Previous status, or None for the first status of a new row.
        to_status: New status.
        reason: Short explanation.
        actor: Who or what caused the change.
    """
    conn.execute(
        "INSERT INTO status_history (transaction_id, from_status, to_status, reason, actor) "
        "VALUES (?, ?, ?, ?, ?)",
        (transaction_id, from_status, to_status, reason, actor),
    )
