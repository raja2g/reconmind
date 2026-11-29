"""Load the lines that may be reconciled, and group them.

Purpose:
    Decide which stored transactions the rule engine is allowed to look at: only OPEN
    rows, never repeats, and only for company and GL pairs that are currently active in
    the configured matrix. Then group them by company, GL and assignment.

Concepts used (good interview topics):
    * Scope as a hard boundary: the SQL filter and the grouping key both include company
      and GL, so a match across companies or GL accounts is impossible by construction.
    * Defence in depth: ``assert_same_scope`` re-checks the rule inside the matcher
      path, so a coding mistake cannot silently mix companies.
    * Deterministic ordering: groups and lines are sorted, so the same data always gives
      the same result.

Finance example:
    Company 1001 and company 1002 both have an assignment "CTR-1" with opposite amounts.
    They must never offset each other; they land in different groups.

Used by:
    ``reconmind.rules.matcher`` callers and ``scripts/reconcile_preview.py``.
"""

from __future__ import annotations

import logging
import sqlite3
from datetime import date

from reconmind.rules.model import Line, ScopeViolation

logger = logging.getLogger(__name__)

_OPEN_LINES_SQL = """
SELECT t.id, t.company_code, t.gl_account, t.assignment, t.document_number,
       t.document_type, t.role, t.posting_date, t.posting_period, t.text, t.currency,
       t.currency_exponent, t.amount_minor
FROM transactions t
WHERE t.effective_status = 'OPEN'
  AND t.is_repeat = 0
  AND EXISTS (SELECT 1 FROM config_matrix m
              WHERE m.company_code = t.company_code
                AND m.gl_account = t.gl_account
                AND m.active = 1)
ORDER BY t.company_code, t.gl_account, t.assignment, t.document_number, t.id
"""


def load_open_lines(conn: sqlite3.Connection) -> list[Line]:
    """Load every transaction that is eligible for reconciliation.

    Eligible means: effective status OPEN, not a repeat of an earlier row, and the
    company and GL pair is active in the matrix right now. Cleared, held, out-of-scope
    and repeat rows are never returned.

    Args:
        conn: An open connection.

    Returns:
        The lines in a fixed order.
    """
    lines = [
        Line(
            tx_id=r["id"],
            company_code=r["company_code"],
            gl_account=r["gl_account"],
            assignment=r["assignment"],
            document_number=r["document_number"],
            document_type=r["document_type"],
            role=r["role"],
            posting_date=date.fromisoformat(r["posting_date"]),
            posting_period=r["posting_period"],
            text=r["text"],
            currency=r["currency"],
            currency_exponent=r["currency_exponent"],
            amount_minor=r["amount_minor"],
        )
        for r in conn.execute(_OPEN_LINES_SQL)
    ]
    logger.info("Loaded %d open lines eligible for reconciliation", len(lines))
    return lines


def group_lines(lines: list[Line]) -> dict[str, list[Line]]:
    """Group lines by company, GL and assignment.

    Args:
        lines: Lines to group.

    Returns:
        Mapping of group key to its lines, with keys in sorted order.
    """
    groups: dict[str, list[Line]] = {}
    for line in lines:
        groups.setdefault(line.group_key, []).append(line)
    return {key: groups[key] for key in sorted(groups)}


def assert_same_scope(lines: list[Line]) -> None:
    """Check that all lines belong to one company, one GL account and one assignment.

    Args:
        lines: The lines of one group.

    Raises:
        ScopeViolation: If the lines are mixed.
    """
    scopes = {(line.company_code, line.gl_account, line.assignment) for line in lines}
    if len(scopes) > 1:
        raise ScopeViolation(f"A group must have one company, GL and assignment, got {scopes}")
