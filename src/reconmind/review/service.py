"""Saving the agent's result and applying the SME's decisions (Day 11).

The exceptions table is the single source of truth for where a case stands:

    NEW / INFO_REQUESTED / ERROR  --analyse-->  ANALYSING  -->  AWAITING_SME  (or ERROR, or back to NEW on a budget stop)
    AWAITING_SME  --approve-->  CLOSED_APPROVED       (E01 with a valid key: both sides are cleared by the SME)
                  --reject-->   CLOSED_REJECTED       (lines stay open; the SME clears them outside, CLR arrives later)
                  --request more information-->  INFO_REQUESTED  (at most MAX_INFO_ROUNDS times), then analyse again

Rules that matter:
  * Only a person clears lines here (cleared_by SME). The agent never writes to transactions.
  * Approve re-checks everything in Python at click time. If the lines changed or no longer net to zero, nothing is
    cleared, the approval is refused and the exception goes back to NEW for a new analysis (stale answer).
  * A result saved for an exception that changed while the agent was working is discarded.
  * Every step is written to the audit log (actor type SME or AGENT, with the name and where the name came from).
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from typing import Any

from reconmind.db.audit import log_event
from reconmind.db.connection import transaction
from reconmind.db.history import record_status_change

logger = logging.getLogger(__name__)

MAX_INFO_ROUNDS = 2
MAX_DOCS_PER_SIDE = 8
LEASING_ROLE = "LEASING"
ACTOR_AGENT = "AGENT"
ACTOR_SME = "SME"
AGENT_NAME = "reconmind-agent"
NOW = "strftime('%Y-%m-%dT%H:%M:%SZ', 'now')"
UNRESOLVED = ("NEW", "ANALYSING", "AWAITING_SME", "INFO_REQUESTED", "ERROR")

EVENT_ANALYSED = "EXCEPTION_ANALYSED"
EVENT_ANALYSIS_FAILED = "EXCEPTION_ANALYSIS_FAILED"
EVENT_ANALYSIS_STOPPED = "EXCEPTION_ANALYSIS_STOPPED_BUDGET"
EVENT_DISCARDED = "ANALYSIS_DISCARDED_STALE"
EVENT_APPROVED = "EXCEPTION_APPROVED"
EVENT_REJECTED = "EXCEPTION_REJECTED"
EVENT_INFO_REQUESTED = "EXCEPTION_INFO_REQUESTED"
EVENT_REFUSED = "APPROVAL_REFUSED_STALE"
EVENT_RESOLVED = "EXCEPTION_RESOLVED_BY_SME_CLEAR"
EVENT_HELD = "HELD_ROW_DECISION"

HELD_DECISIONS = ("RELEASE_OPEN", "MARK_CLEARED", "KEEP_HELD")


class DecisionError(RuntimeError):
    """A decision cannot be applied (wrong status, round limit, missing input)."""


class StaleApproval(DecisionError):
    """The data changed since the agent looked; nothing was cleared."""


class ClearRefused(RuntimeError):
    """The lines can no longer be cleared together (the reason is in the message)."""


@dataclass
class ClearPlan:
    group_key: str
    other_group_key: str
    transaction_ids: list[int]
    total_minor: int


@dataclass
class ApprovalResult:
    exception_id: int
    category_code: str | None
    cleared_transaction_ids: list[int] = field(default_factory=list)
    match_group_id: int | None = None
    resolved_exception_ids: list[int] = field(default_factory=list)


# ---------------------------------------------------------------------------- helpers
def _exception(conn, exception_id: int):
    row = conn.execute("SELECT * FROM exceptions WHERE id = ?", (exception_id,)).fetchone()
    if row is None:
        raise DecisionError(f"exception {exception_id} not found")
    return row


def _has_newer_revision(conn, exception_id: int) -> bool:
    return conn.execute(
        "SELECT 1 FROM exceptions WHERE previous_exception_id = ? LIMIT 1", (exception_id,)
    ).fetchone() is not None


def _evidence_score(analysis: dict[str, Any]) -> float | None:
    supports = contradicts = 0
    for item in analysis.get("evidence") or []:
        flag = item.get("supports") if isinstance(item, dict) else None
        supports += flag is True
        contradicts += flag is False
    total = supports + contradicts
    return round(supports / total, 2) if total else None


def _clip01(value: Any) -> float | None:
    try:
        return max(0.0, min(1.0, float(value)))
    except (TypeError, ValueError):
        return None


def _insert_approval(conn, exc, decision: str, comment: str, responder: str) -> None:
    conn.execute(
        "INSERT INTO approvals (subject_type, subject_id, decision, comment, responder, revision_no) "
        "VALUES ('EXCEPTION', ?, ?, ?, ?, ?)",
        (exc["id"], decision, comment or "", responder, exc["revision_no"]),
    )


def _audit_sme(conn, event: str, exc, responder: str, source: str, details: dict[str, Any]) -> None:
    details = dict(details, name_source=source)
    log_event(conn, event, ACTOR_SME, responder, details, correlation_id=exc["correlation_id"])


# ---------------------------------------------------------------------------- analysis (the agent's side)
def begin_analysis(conn, exception_id: int) -> dict[str, Any]:
    """Mark an exception ANALYSING and remember what it looked like, so a stale result can be discarded later."""
    exc = _exception(conn, exception_id)
    if exc["status"] not in ("NEW", "INFO_REQUESTED", "ERROR"):
        raise DecisionError(f"exception {exception_id} is {exc['status']}; it cannot be analysed now")
    with transaction(conn):
        conn.execute(f"UPDATE exceptions SET status = 'ANALYSING', updated_at = {NOW} WHERE id = ?", (exception_id,))
    return {
        "lines_sig": exc["lines_sig"],
        "revision_no": exc["revision_no"],
        "loop_count": exc["loop_count"],
        "sme_instruction": exc["sme_instruction"] or "",
    }


def mark_analysis_error(conn, exception_id: int, note: str) -> None:
    exc = _exception(conn, exception_id)
    if exc["status"] != "ANALYSING":
        return
    with transaction(conn):
        conn.execute(f"UPDATE exceptions SET status = 'ERROR', updated_at = {NOW} WHERE id = ?", (exception_id,))
        log_event(conn, EVENT_ANALYSIS_FAILED, ACTOR_AGENT, AGENT_NAME, {"exception_id": exception_id, "note": note[:300]},
                  correlation_id=exc["correlation_id"])


def save_analysis(conn, exception_id: int, state: dict[str, Any], started_lines_sig: str) -> str:
    """Store the agent's result. Returns SAVED, DISCARDED, BUDGET_STOP or ERROR."""
    exc = _exception(conn, exception_id)
    if exc["status"] != "ANALYSING" or exc["lines_sig"] != started_lines_sig or _has_newer_revision(conn, exception_id):
        with transaction(conn):
            log_event(conn, EVENT_DISCARDED, ACTOR_AGENT, AGENT_NAME,
                      {"exception_id": exception_id, "status_now": exc["status"]}, correlation_id=exc["correlation_id"])
        return "DISCARDED"

    route = state.get("route")
    analysis = state.get("analysis") or {}
    final = state.get("final") or {}
    if route == "AWAITING_SME" and final:
        evidence = {
            "evidence": analysis.get("evidence"),
            "flags": final.get("flags", []),
            "netting": state.get("netting", {}),
            "policy_sources": (state.get("policy") or {}).get("sources", []),
            "cited_sources": analysis.get("cited_sources", []),
            "raw_proposed_match_group_key": analysis.get("proposed_match_group_key"),
            "agent_run_ids": state.get("run_ids", []),
            "cost_usd": state.get("cost_usd"),
            "tool_calls": state.get("tool_calls"),
        }
        with transaction(conn):
            conn.execute(
                "UPDATE exceptions SET status = 'AWAITING_SME', category_code = ?, confidence = ?, evidence_score = ?, "
                f"final_score = ?, rationale = ?, evidence_json = ?, proposed_group_key = ?, updated_at = {NOW} WHERE id = ?",
                (final.get("category_code"), _clip01(final.get("confidence")), _evidence_score(analysis),
                 _clip01(final.get("score")), analysis.get("rationale"), json.dumps(evidence, default=str),
                 final.get("proposed_match_group_key"), exception_id),
            )
            log_event(conn, EVENT_ANALYSED, ACTOR_AGENT, AGENT_NAME,
                      {"exception_id": exception_id, "category": final.get("category_code"),
                       "confidence": final.get("confidence"), "score": final.get("score"), "flags": final.get("flags", []),
                       "proposed_match_group_key": final.get("proposed_match_group_key"),
                       "run_ids": state.get("run_ids", [])}, correlation_id=exc["correlation_id"])
        return "SAVED"

    if route == "BUDGET_STOP":
        with transaction(conn):
            conn.execute(f"UPDATE exceptions SET status = 'NEW', updated_at = {NOW} WHERE id = ?", (exception_id,))
            log_event(conn, EVENT_ANALYSIS_STOPPED, ACTOR_AGENT, AGENT_NAME, {"exception_id": exception_id},
                      correlation_id=exc["correlation_id"])
        return "BUDGET_STOP"

    with transaction(conn):
        conn.execute(
            f"UPDATE exceptions SET status = 'ERROR', evidence_json = ?, updated_at = {NOW} WHERE id = ?",
            (json.dumps({"problems": state.get("problems", []), "route": route}, default=str), exception_id),
        )
        log_event(conn, EVENT_ANALYSIS_FAILED, ACTOR_AGENT, AGENT_NAME,
                  {"exception_id": exception_id, "route": route, "problems": state.get("problems", [])},
                  correlation_id=exc["correlation_id"])
    return "ERROR"


def analyse_and_save(conn, deps, exception_id: int) -> tuple[str, dict[str, Any]]:
    """Run the agent on one exception (with the SME's latest instruction, if any) and store the result."""
    from reconmind.agent.graph import run_agent

    started = begin_analysis(conn, exception_id)
    try:
        state = run_agent(deps, exception_id, started["sme_instruction"], started["loop_count"])
    except Exception as exc:  # noqa: BLE001
        mark_analysis_error(conn, exception_id, f"{type(exc).__name__}: {exc}")
        raise
    return save_analysis(conn, exception_id, state, started["lines_sig"]), state


# ---------------------------------------------------------------------------- the SME's decisions
def _require_reviewable(conn, exception_id: int):
    exc = _exception(conn, exception_id)
    if exc["status"] != "AWAITING_SME":
        raise DecisionError(f"exception {exception_id} is {exc['status']}; only AWAITING_SME can be decided")
    if _has_newer_revision(conn, exception_id):
        raise StaleApproval(f"exception {exception_id} has a newer revision; decide on that one")
    return exc


def build_clear_plan(conn, exc, proposed_key: str) -> ClearPlan:
    """Work out which lines an E01 approval would clear, and check in Python that they still can be."""
    try:
        candidates = {c.get("group_key") for c in json.loads(exc["candidates_json"] or "[]")}
    except ValueError:
        candidates = set()
    if proposed_key not in candidates:
        raise ClearRefused("the proposed group is not a candidate of this exception")
    parts = proposed_key.split("|", 2)
    if len(parts) != 3 or parts[0] != exc["company_code"] or parts[1] != exc["gl_account"]:
        raise ClearRefused("the proposed group is in another company or GL account")

    own = conn.execute(
        "SELECT t.* FROM exception_lines l JOIN transactions t ON t.id = l.transaction_id WHERE l.exception_id = ?",
        (exc["id"],),
    ).fetchall()
    other = conn.execute(
        "SELECT * FROM transactions WHERE company_code = ? AND gl_account = ? AND assignment = ? "
        "AND effective_status = 'OPEN' AND is_repeat = 0",
        parts,
    ).fetchall()
    if not own or not other:
        raise ClearRefused("one side has no lines")
    rows = list(own) + list(other)
    if len({r["id"] for r in rows}) != len(rows):
        raise ClearRefused("the two sides share a line")
    for row in own:
        if row["effective_status"] != "OPEN" or row["is_repeat"]:
            raise ClearRefused(f"line {row['document_number']} is no longer open")
    if len({r["currency"] for r in rows}) != 1:
        raise ClearRefused("the lines are in more than one currency")
    if sum(r["amount_minor"] for r in rows) != 0:
        raise ClearRefused("the lines no longer net to zero")
    if any(r["role"] is None for r in rows):
        raise ClearRefused("a line has no role")
    lease_docs = {r["document_number"] for r in rows if r["role"] == LEASING_ROLE}
    other_docs = {r["document_number"] for r in rows if r["role"] != LEASING_ROLE}
    if not lease_docs or not other_docs:
        raise ClearRefused("both a leasing and an invoice-side document are needed")
    if len(lease_docs) > MAX_DOCS_PER_SIDE or len(other_docs) > MAX_DOCS_PER_SIDE:
        raise ClearRefused(f"more than {MAX_DOCS_PER_SIDE} documents on one side")
    total = abs(sum(r["amount_minor"] for r in rows if r["role"] == LEASING_ROLE))
    return ClearPlan(exc["group_key"], proposed_key, [int(r["id"]) for r in rows], total)


def _apply_clear(conn, exc, plan: ClearPlan, responder: str) -> tuple[int, list[int]]:
    """Clear the planned lines as one match group. Call inside a transaction."""
    if exc["last_run_id"] is None:
        raise ClearRefused("the exception has no reconciliation run")
    group_key = " + ".join(sorted([plan.group_key, plan.other_group_key]))
    group_id = int(conn.execute(
        "INSERT INTO match_groups (run_id, group_key, match_type, basis, auto_cleared, total_minor) "
        "VALUES (?, ?, 'CROSS_ASSIGNMENT', 'SME_APPROVED', 0, ?)",
        (exc["last_run_id"], group_key, plan.total_minor),
    ).lastrowid)
    for transaction_id in plan.transaction_ids:
        changed = conn.execute(
            "UPDATE transactions SET effective_status = 'CLEARED', cleared_by = 'SME', match_group_id = ? "
            "WHERE id = ? AND effective_status = 'OPEN' AND is_repeat = 0",
            (group_id, transaction_id),
        ).rowcount
        if changed != 1:
            raise ClearRefused(f"transaction {transaction_id} changed while clearing")
        record_status_change(conn, transaction_id, "OPEN", "CLEARED",
                             f"Cleared by SME approval of exception {exc['id']} (E01)", responder)
    marks = ",".join("?" * len(plan.transaction_ids))
    siblings = conn.execute(
        f"SELECT DISTINCT e.id, e.correlation_id FROM exceptions e JOIN exception_lines l ON l.exception_id = e.id "
        f"WHERE l.transaction_id IN ({marks}) AND e.id != ? AND e.status IN {UNRESOLVED!r}",
        (*plan.transaction_ids, exc["id"]),
    ).fetchall()
    resolved: list[int] = []
    for sibling in siblings:
        left = conn.execute(
            "SELECT COUNT(*) FROM exception_lines l JOIN transactions t ON t.id = l.transaction_id "
            "WHERE l.exception_id = ? AND t.effective_status != 'CLEARED'", (sibling["id"],),
        ).fetchone()[0]
        if left == 0:
            conn.execute(
                "UPDATE exceptions SET status = 'RESOLVED_BY_MATCH', close_reason = ?, "
                f"closed_at = {NOW}, updated_at = {NOW} WHERE id = ?",
                (f"Cleared together with exception {exc['id']} by SME approval", sibling["id"]),
            )
            log_event(conn, EVENT_RESOLVED, ACTOR_SME, responder,
                      {"exception_id": sibling["id"], "cleared_with": exc["id"]}, correlation_id=sibling["correlation_id"])
            resolved.append(int(sibling["id"]))
    return group_id, resolved


def _send_back(conn, exc, responder: str, source: str, reason: str) -> None:
    with transaction(conn):
        conn.execute(f"UPDATE exceptions SET status = 'NEW', updated_at = {NOW} WHERE id = ?", (exc["id"],))
        _audit_sme(conn, EVENT_REFUSED, exc, responder, source, {"exception_id": exc["id"], "reason": reason})


def approve(conn, exception_id: int, responder: str, comment: str = "", name_source: str = "typed") -> ApprovalResult:
    """Approve the agent's classification. For E01 with a valid proposed key this also clears both sides."""
    exc = _require_reviewable(conn, exception_id)
    plan = None
    key = exc["proposed_group_key"]
    if exc["category_code"] == "E01" and key:
        try:
            plan = build_clear_plan(conn, exc, key)
        except ClearRefused as why:
            _send_back(conn, exc, responder, name_source, str(why))
            raise StaleApproval(f"nothing was cleared: {why}. The exception goes back for a new analysis.") from why
    result = ApprovalResult(exception_id, exc["category_code"])
    try:
        with transaction(conn):
            _insert_approval(conn, exc, "APPROVE", comment, responder)
            if plan:
                result.match_group_id, result.resolved_exception_ids = _apply_clear(conn, exc, plan, responder)
                result.cleared_transaction_ids = list(plan.transaction_ids)
            conn.execute(
                "UPDATE exceptions SET status = 'CLOSED_APPROVED', close_reason = ?, "
                f"closed_at = {NOW}, updated_at = {NOW} WHERE id = ?",
                ("Approved by SME" + (" and cleared" if plan else ""), exception_id),
            )
            _audit_sme(conn, EVENT_APPROVED, exc, responder, name_source,
                       {"exception_id": exception_id, "category": exc["category_code"], "comment": comment,
                        "cleared_transaction_ids": result.cleared_transaction_ids,
                        "match_group_id": result.match_group_id, "resolved_exceptions": result.resolved_exception_ids})
    except ClearRefused as why:
        _send_back(conn, exc, responder, name_source, str(why))
        raise StaleApproval(f"nothing was cleared: {why}. The exception goes back for a new analysis.") from why
    return result


def reject(conn, exception_id: int, responder: str, comment: str = "", name_source: str = "typed") -> None:
    """Reject the classification. The lines stay open; the SME clears them outside and CLR arrives in a later batch."""
    exc = _require_reviewable(conn, exception_id)
    with transaction(conn):
        _insert_approval(conn, exc, "REJECT", comment, responder)
        conn.execute(
            f"UPDATE exceptions SET status = 'CLOSED_REJECTED', close_reason = ?, closed_at = {NOW}, updated_at = {NOW} "
            "WHERE id = ?", (comment.strip() or "Rejected by SME", exception_id),
        )
        _audit_sme(conn, EVENT_REJECTED, exc, responder, name_source,
                   {"exception_id": exception_id, "category": exc["category_code"], "comment": comment})


def request_info(conn, exception_id: int, responder: str, instruction: str, name_source: str = "typed") -> int:
    """Ask the agent to look again with the SME's instruction. Returns the round number (1 or 2)."""
    exc = _require_reviewable(conn, exception_id)
    if not instruction or not instruction.strip():
        raise DecisionError("an instruction is required")
    if exc["loop_count"] >= MAX_INFO_ROUNDS:
        raise DecisionError(f"the limit of {MAX_INFO_ROUNDS} rounds is reached; approve or reject")
    round_no = exc["loop_count"] + 1
    with transaction(conn):
        _insert_approval(conn, exc, "REQUEST_INFO", instruction.strip(), responder)
        conn.execute(
            f"UPDATE exceptions SET status = 'INFO_REQUESTED', sme_instruction = ?, loop_count = ?, updated_at = {NOW} "
            "WHERE id = ?", (instruction.strip(), round_no, exception_id),
        )
        _audit_sme(conn, EVENT_INFO_REQUESTED, exc, responder, name_source,
                   {"exception_id": exception_id, "round": round_no, "instruction": instruction.strip()})
    return round_no


# ---------------------------------------------------------------------------- HELD rows (reason code other than blank or CLR)
def held_decision(conn, transaction_id: int, decision: str, responder: str, comment: str = "",
                  name_source: str = "typed") -> None:
    """RELEASE_OPEN, MARK_CLEARED (cleared by SME) or KEEP_HELD for one held line."""
    if decision not in HELD_DECISIONS:
        raise DecisionError(f"decision must be one of {HELD_DECISIONS}")
    row = conn.execute("SELECT * FROM transactions WHERE id = ?", (transaction_id,)).fetchone()
    if row is None:
        raise DecisionError(f"transaction {transaction_id} not found")
    if row["effective_status"] != "HELD" or row["is_repeat"]:
        raise DecisionError(f"transaction {transaction_id} is not a held original line")
    with transaction(conn):
        conn.execute(
            "INSERT INTO approvals (subject_type, subject_id, decision, comment, responder) VALUES ('HELD', ?, ?, ?, ?)",
            (transaction_id, decision, comment or "", responder),
        )
        if decision == "RELEASE_OPEN":
            conn.execute("UPDATE transactions SET effective_status = 'OPEN', cleared_by = NULL WHERE id = ?", (transaction_id,))
            record_status_change(conn, transaction_id, "HELD", "OPEN", f"Released by SME. {comment}".strip(), responder)
        elif decision == "MARK_CLEARED":
            conn.execute("UPDATE transactions SET effective_status = 'CLEARED', cleared_by = 'SME' WHERE id = ?",
                         (transaction_id,))
            record_status_change(conn, transaction_id, "HELD", "CLEARED", f"Marked cleared by SME. {comment}".strip(), responder)
        log_event(conn, EVENT_HELD, ACTOR_SME, responder,
                  {"transaction_id": transaction_id, "decision": decision, "comment": comment, "name_source": name_source})


# ---------------------------------------------------------------------------- reading
def queue(conn, status: str = "AWAITING_SME") -> list[Any]:
    return conn.execute(
        "SELECT id, group_key, rule_reason, category_code, confidence, final_score, loop_count FROM exceptions "
        "WHERE status = ? ORDER BY id", (status,)).fetchall()


def held_rows(conn) -> list[Any]:
    return conn.execute(
        "SELECT id, company_code, gl_account, document_number, document_type, assignment, amount_minor, currency, "
        "source_reason_code FROM transactions WHERE effective_status = 'HELD' AND is_repeat = 0 ORDER BY id").fetchall()
