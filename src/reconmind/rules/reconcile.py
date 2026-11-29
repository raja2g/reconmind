"""The reconciliation run: plan what to do, then apply it in one transaction.

Purpose:
    Tie the rule engine together. ``plan_reconciliation`` reads the open lines and works
    out every match and every exception without touching the database. ``apply_plan``
    then writes it: clears exact matches, records the status history, and creates,
    revises or resolves exceptions.

Concepts used (good interview topics):
    * Plan, then apply: a pure planning step (easy to test, safe to preview) followed by a
      single atomic write.
    * Idempotency: running again on unchanged data changes nothing. Cleared lines are no
      longer loaded, and an exception with the same signature is only touched.
    * Exception lifecycle: new, revised when its lines change, resolved when a later
      import makes the group match or the lines disappear, and suppressed when a closed
      exception would reappear unchanged.
    * Evidence trail: every clearing writes a status-history row; every exception event
      writes an audit event carrying the exception's own correlation ID.
    * The AI plays no part here. Python alone decides what is cleared.

Finance example:
    Monday: invoice missing for lease CTR-1001-012, so an exception is created. Tuesday's
    file brings the invoice. The run pairs them, clears both lines with CLR, and resolves
    the exception with reason MATCHED. Nobody had to touch it.

Used by:
    ``scripts/reconcile.py`` and ``scripts/reconcile_preview.py``.
"""

from __future__ import annotations

import json
import logging
import sqlite3
import uuid
from collections import Counter
from dataclasses import dataclass, field

from reconmind.db import repo
from reconmind.db.audit import log_event
from reconmind.db.connection import transaction
from reconmind.db.history import record_status_change
from reconmind.rules.cross_assignment import CrossResult, find_cross_assignment
from reconmind.rules.exceptions import ExceptionSpec, build_exception_spec
from reconmind.rules.matcher import match_all
from reconmind.rules.model import GroupResult, Line, Match
from reconmind.rules.scope import load_open_lines

logger = logging.getLogger(__name__)

ACTOR_RULE_ENGINE = "RULE_ENGINE"
ACTOR_NAME = "reconcile"
CLOSED_STATUSES = ("CLOSED_APPROVED", "CLOSED_REJECTED", "RESOLVED_BY_MATCH")
KEEP_STATUSES = ("AWAITING_SME",)  # a waiting card keeps its status when lines change

EVENT_RECONCILIATION = "RECONCILIATION_COMPLETED"
EVENT_EXCEPTION_CREATED = "EXCEPTION_CREATED"
EVENT_EXCEPTION_REVISED = "EXCEPTION_REVISED"
EVENT_EXCEPTION_RESOLVED = "EXCEPTION_RESOLVED"

CLOSE_MATCHED = "MATCHED"
CLOSE_NO_LONGER_OPEN = "NO_LONGER_OPEN"


@dataclass
class ReconciliationPlan:
    """The outcome of the planning step (nothing written yet).

    Attributes:
        lines: Open lines that were considered.
        results: Matcher results per group.
        cross: Cross-assignment findings.
        matches: Every match to clear (in-group and cross-assignment).
        specs: Exception specifications.
        matched_group_keys: Group keys that take part in any match.
    """

    lines: list[Line]
    results: list[GroupResult]
    cross: CrossResult
    matches: list[Match]
    specs: list[ExceptionSpec]
    matched_group_keys: set[str] = field(default_factory=set)


@dataclass
class ReconciliationSummary:
    """What an applied run did.

    Attributes:
        run_id: Id of the reconciliation_runs record.
        lines_considered: Open lines examined.
        groups: Groups examined.
        matches_by_type: Number of matches per match type.
        rows_cleared: Transactions cleared by the rule engine.
        exceptions_created: New exceptions.
        exceptions_revised: Open exceptions whose lines changed.
        exceptions_unchanged: Open exceptions seen again unchanged.
        exceptions_suppressed: Closed exceptions that would reappear unchanged.
        exceptions_resolved: Open exceptions closed because the group matched or vanished.
    """

    run_id: int
    lines_considered: int
    groups: int
    matches_by_type: dict[str, int]
    rows_cleared: int
    exceptions_created: int = 0
    exceptions_revised: int = 0
    exceptions_unchanged: int = 0
    exceptions_suppressed: int = 0
    exceptions_resolved: int = 0

    def as_dict(self) -> dict[str, object]:
        """Return the summary as a plain dictionary (for audit and display)."""
        return dict(self.__dict__)


def plan_reconciliation(conn: sqlite3.Connection) -> ReconciliationPlan:
    """Work out all matches and exceptions for the current open lines, without writing.

    Args:
        conn: An open connection with seeded configuration.

    Returns:
        The plan.
    """
    max_units = repo.get_int_param(conn, "netting_max_lines_per_side")
    require_text = repo.get_bool_param(conn, "require_text_corroboration")
    lines = load_open_lines(conn)
    results = match_all(lines, max_units)
    cross = find_cross_assignment(results, max_units, require_text)
    matches = [m for r in results for m in r.matches] + cross.matches
    specs = [s for r in results if (s := build_exception_spec(r, cross)) is not None]
    matched_keys = {r.group_key for r in results if r.matches}
    for match in cross.matches:
        matched_keys.update(match.group_key.split(" + "))
    logger.info(
        "Plan: %d lines, %d groups, %d matches, %d exceptions",
        len(lines), len(results), len(matches), len(specs),
    )
    return ReconciliationPlan(lines, results, cross, matches, specs, matched_keys)


def _clear_matches(conn: sqlite3.Connection, run_id: int, matches: list[Match]) -> int:
    """Write match groups and clear their transactions. Returns rows cleared."""
    cleared = 0
    for match in matches:
        cursor = conn.execute(
            "INSERT INTO match_groups (run_id, group_key, match_type, basis, auto_cleared, "
            "total_minor) VALUES (?, ?, ?, ?, 1, ?)",
            (run_id, match.group_key, match.match_type, match.basis, match.amount_minor),
        )
        match_id = int(cursor.lastrowid)
        for tx_id in match.tx_ids:
            updated = conn.execute(
                "UPDATE transactions SET effective_status = 'CLEARED', cleared_by = "
                "'RULE_ENGINE', match_group_id = ? WHERE id = ? AND effective_status = 'OPEN' "
                "AND is_repeat = 0",
                (match_id, tx_id),
            ).rowcount
            if updated != 1:  # the plan and the database disagree: stop, roll everything back
                raise RuntimeError(f"Transaction {tx_id} was not open when clearing match {match_id}")
            record_status_change(
                conn, tx_id, "OPEN", "CLEARED",
                f"Auto-cleared by the rule engine: {match.match_type} match group {match_id}",
                ACTOR_NAME,
            )
            cleared += 1
    return cleared


def _latest_exceptions(conn: sqlite3.Connection) -> dict[str, sqlite3.Row]:
    """Return the most recent exception row for every group key."""
    rows = conn.execute(
        "SELECT e.* FROM exceptions e JOIN "
        "(SELECT group_key, MAX(id) AS last_id FROM exceptions GROUP BY group_key) m "
        "ON e.id = m.last_id"
    ).fetchall()
    return {r["group_key"]: r for r in rows}


def _write_lines(conn: sqlite3.Connection, exception_id: int, spec: ExceptionSpec) -> None:
    """Replace the exception's line links."""
    conn.execute("DELETE FROM exception_lines WHERE exception_id = ?", (exception_id,))
    conn.executemany(
        "INSERT INTO exception_lines (exception_id, transaction_id) VALUES (?, ?)",
        [(exception_id, tx_id) for tx_id in spec.tx_ids],
    )


def _fields(spec: ExceptionSpec) -> tuple[object, ...]:
    """Column values shared by insert and revise, in a fixed order."""
    return (
        spec.rule_reason, spec.suggested_category, ",".join(spec.hints), ",".join(spec.flags),
        spec.currency, spec.currency_exponent, spec.leasing_net_minor, spec.invoice_net_minor,
        spec.diff_minor, json.dumps(list(spec.candidates), sort_keys=True), spec.signature,
    )


def _create_exception(
    conn: sqlite3.Connection, run_id: int, spec: ExceptionSpec, revision: int, previous: int | None
) -> int:
    """Insert a new exception and its lines; audit the event. Returns the exception id."""
    correlation_id = str(uuid.uuid4())
    cursor = conn.execute(
        "INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, "
        "rule_reason, suggested_category, hints, flags, currency, currency_exponent, "
        "leasing_net_minor, invoice_net_minor, diff_minor, candidates_json, lines_sig, "
        "revision_no, previous_exception_id, first_run_id, last_run_id) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (correlation_id, spec.group_key, spec.company_code, spec.gl_account, spec.assignment,
         *_fields(spec), revision, previous, run_id, run_id),
    )
    exception_id = int(cursor.lastrowid)
    _write_lines(conn, exception_id, spec)
    log_event(
        conn, EVENT_EXCEPTION_CREATED, ACTOR_RULE_ENGINE, ACTOR_NAME,
        {"exception_id": exception_id, "group_key": spec.group_key, "revision": revision,
         "rule_reason": spec.rule_reason, "suggested": spec.suggested_category,
         "previous_exception_id": previous},
        correlation_id=correlation_id,
    )
    return exception_id


def _revise_exception(
    conn: sqlite3.Connection, run_id: int, row: sqlite3.Row, spec: ExceptionSpec
) -> None:
    """Update an open exception whose lines changed and bump its revision number."""
    status = row["status"] if row["status"] in KEEP_STATUSES else "NEW"
    conn.execute(
        "UPDATE exceptions SET rule_reason = ?, suggested_category = ?, hints = ?, flags = ?, "
        "currency = ?, currency_exponent = ?, leasing_net_minor = ?, invoice_net_minor = ?, "
        "diff_minor = ?, candidates_json = ?, lines_sig = ?, revision_no = revision_no + 1, "
        "status = ?, last_run_id = ?, updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') "
        "WHERE id = ?",
        (*_fields(spec), status, run_id, row["id"]),
    )
    _write_lines(conn, int(row["id"]), spec)
    log_event(
        conn, EVENT_EXCEPTION_REVISED, ACTOR_RULE_ENGINE, ACTOR_NAME,
        {"exception_id": row["id"], "group_key": spec.group_key,
         "revision": row["revision_no"] + 1, "rule_reason": spec.rule_reason,
         "kept_status": status},
        correlation_id=row["correlation_id"],
    )


def _persist_exceptions(
    conn: sqlite3.Connection, run_id: int, plan: ReconciliationPlan, summary: ReconciliationSummary
) -> None:
    """Create, revise, touch, suppress and resolve exceptions according to the plan."""
    latest = _latest_exceptions(conn)
    current_keys = {spec.group_key for spec in plan.specs}
    for spec in plan.specs:
        row = latest.get(spec.group_key)
        if row is None:
            _create_exception(conn, run_id, spec, 1, None)
            summary.exceptions_created += 1
        elif row["status"] not in CLOSED_STATUSES:
            if row["lines_sig"] == spec.signature:
                conn.execute("UPDATE exceptions SET last_run_id = ? WHERE id = ?", (run_id, row["id"]))
                summary.exceptions_unchanged += 1
            else:
                _revise_exception(conn, run_id, row, spec)
                summary.exceptions_revised += 1
        elif row["lines_sig"] == spec.signature:
            summary.exceptions_suppressed += 1  # closed and unchanged: do not reappear
        else:
            _create_exception(conn, run_id, spec, int(row["revision_no"]) + 1, int(row["id"]))
            summary.exceptions_created += 1
    for key, row in latest.items():
        if key in current_keys or row["status"] in CLOSED_STATUSES:
            continue
        reason = CLOSE_MATCHED if key in plan.matched_group_keys else CLOSE_NO_LONGER_OPEN
        conn.execute(
            "UPDATE exceptions SET status = 'RESOLVED_BY_MATCH', close_reason = ?, last_run_id = ?, "
            "closed_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), "
            "updated_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now') WHERE id = ?",
            (reason, run_id, row["id"]),
        )
        log_event(
            conn, EVENT_EXCEPTION_RESOLVED, ACTOR_RULE_ENGINE, ACTOR_NAME,
            {"exception_id": row["id"], "group_key": key, "close_reason": reason},
            correlation_id=row["correlation_id"],
        )
        summary.exceptions_resolved += 1


def apply_plan(
    conn: sqlite3.Connection, plan: ReconciliationPlan, batch_id: int | None = None
) -> ReconciliationSummary:
    """Write a plan to the database in one transaction.

    Args:
        conn: An open connection.
        plan: The plan from ``plan_reconciliation``.
        batch_id: Import batch this run follows, if any.

    Returns:
        A summary of what was written.
    """
    with transaction(conn):
        run_id = int(
            conn.execute("INSERT INTO reconciliation_runs (batch_id) VALUES (?)", (batch_id,)).lastrowid
        )
        summary = ReconciliationSummary(
            run_id=run_id,
            lines_considered=len(plan.lines),
            groups=len(plan.results),
            matches_by_type=dict(Counter(m.match_type for m in plan.matches)),
            rows_cleared=_clear_matches(conn, run_id, plan.matches),
        )
        _persist_exceptions(conn, run_id, plan, summary)
        counts = summary.as_dict()
        conn.execute(
            "UPDATE reconciliation_runs SET finished_at = strftime('%Y-%m-%dT%H:%M:%SZ', 'now'), "
            "counts_json = ? WHERE id = ?",
            (json.dumps(counts, sort_keys=True), run_id),
        )
        log_event(conn, EVENT_RECONCILIATION, ACTOR_RULE_ENGINE, ACTOR_NAME, counts)
    logger.info("Reconciliation run %d applied: %s", run_id, summary)
    return summary


def run_reconciliation(
    conn: sqlite3.Connection, batch_id: int | None = None
) -> ReconciliationSummary:
    """Plan and apply a reconciliation run.

    Args:
        conn: An open connection with seeded configuration.
        batch_id: Import batch this run follows, if any.

    Returns:
        A summary of what was written.
    """
    return apply_plan(conn, plan_reconciliation(conn), batch_id)
