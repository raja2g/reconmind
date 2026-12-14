"""Read-only queries behind the screens. No Streamlit in here, so everything can be tested."""
from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

STATUS_ORDER = ("AWAITING_SME", "NEW", "INFO_REQUESTED", "ERROR", "ANALYSING",
                "CLOSED_APPROVED", "CLOSED_REJECTED", "RESOLVED_BY_MATCH")
CLOSED_STATUSES = ("CLOSED_APPROVED", "CLOSED_REJECTED", "RESOLVED_BY_MATCH")
LINE_COLUMNS = ("t.id, t.document_number, t.document_type, t.role, t.assignment, t.text, t.posting_date, "
                "t.amount_minor, t.currency_exponent, t.currency, t.effective_status, t.cleared_by")

REASON_HELP = {
    "EXACT_UNCORROBORATED": "The amounts are equal and opposite, but the invoice text does not mention the lease, so the "
                            "rule engine could not confirm that the documents belong together.",
    "NO_INVOICE_SIDE": "A leasing line has no invoice-side line on its assignment.",
    "NO_LEASING_SIDE": "Invoice-side lines have no leasing line on their assignment.",
    "AMOUNT_DIFF": "Leasing and invoice lines exist on the assignment, but their amounts differ.",
    "MULTI_SOLUTION": "More than one combination of lines nets to zero, so the rule engine did not guess.",
    "TOO_LARGE": "The group has more documents than the netting limit allows.",
    "REVERSAL_OPEN": "A reversal or adjustment posting is still open.",
    "DOCTYPE_NOT_CONFIGURED": "A document type in the group has no role in the configuration.",
    "MIXED_CURRENCY_DOCUMENT": "A document has lines in more than one currency.",
}


def money(minor: Any, exponent: Any) -> str:
    """75000, 2 -> '750.00'."""
    exponent = int(exponent or 0)
    return format(Decimal(int(minor)).scaleb(-exponent), f".{exponent}f")


def _json(text: Any) -> dict[str, Any]:
    try:
        value = json.loads(text) if text else {}
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def _lines(rows) -> list[dict[str, Any]]:
    out = []
    for row in rows:
        item = dict(row)
        item["amount"] = money(item.pop("amount_minor"), item.pop("currency_exponent"))
        out.append(item)
    return out


def dashboard(conn) -> dict[str, Any]:
    def counts(sql: str) -> dict[str, int]:
        return {str(r[0] if r[0] is not None else "-"): int(r[1]) for r in conn.execute(sql)}

    unresolved = "'NEW','ANALYSING','AWAITING_SME','INFO_REQUESTED','ERROR'"
    return {
        "lines": counts("SELECT effective_status, COUNT(*) FROM transactions WHERE is_repeat = 0 GROUP BY effective_status"),
        "repeats": conn.execute("SELECT COUNT(*) FROM transactions WHERE is_repeat = 1").fetchone()[0],
        "cleared_by": counts("SELECT cleared_by, COUNT(*) FROM transactions WHERE is_repeat = 0 "
                             "AND effective_status = 'CLEARED' GROUP BY cleared_by"),
        "exceptions_by_status": counts("SELECT status, COUNT(*) FROM exceptions GROUP BY status"),
        "unresolved_by_category": counts(
            f"SELECT COALESCE(category_code, suggested_category, 'unclassified'), COUNT(*) FROM exceptions "
            f"WHERE status IN ({unresolved}) GROUP BY 1"),
    }


def recent_batches(conn, limit: int = 8) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute("SELECT * FROM import_batches ORDER BY id DESC LIMIT ?", (limit,))]


def live_spend(conn) -> dict[str, Any]:
    row = conn.execute("SELECT COALESCE(SUM(cost_usd), 0), COUNT(*) FROM agent_runs WHERE llm_mode = 'live'").fetchone()
    return {"usd": float(row[0]), "runs": int(row[1])}


def status_counts(conn) -> dict[str, int]:
    return {str(r[0]): int(r[1]) for r in conn.execute("SELECT status, COUNT(*) FROM exceptions GROUP BY status")}


def queue_rows(conn, status: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, group_key, rule_reason, suggested_category, category_code, confidence, final_score, loop_count, "
        "evidence_json FROM exceptions WHERE status = ? ORDER BY id", (status,)).fetchall()
    out = []
    for row in rows:
        flags = _json(row["evidence_json"]).get("flags") or []
        out.append({
            "id": row["id"], "rule_reason": row["rule_reason"], "category": row["category_code"] or row["suggested_category"],
            "confidence": row["confidence"], "score": row["final_score"], "rounds": row["loop_count"],
            "flags": ", ".join(flags), "group": row["group_key"],
        })
    return out


def exception_detail(conn, exception_id: int) -> dict[str, Any] | None:
    from reconmind.review import service

    row = conn.execute("SELECT * FROM exceptions WHERE id = ?", (exception_id,)).fetchone()
    if row is None:
        return None
    exc = dict(row)
    evidence = _json(exc.get("evidence_json"))
    lines = _lines(conn.execute(
        f"SELECT {LINE_COLUMNS} FROM exception_lines l JOIN transactions t ON t.id = l.transaction_id "
        "WHERE l.exception_id = ? ORDER BY t.id", (exception_id,)))
    proposed = exc.get("proposed_group_key")
    candidate_lines: list[dict[str, Any]] = []
    twin = None
    if proposed:
        parts = proposed.split("|", 2)
        if len(parts) == 3:
            candidate_lines = _lines(conn.execute(
                f"SELECT {LINE_COLUMNS} FROM transactions t WHERE t.company_code = ? AND t.gl_account = ? "
                "AND t.assignment = ? AND t.effective_status = 'OPEN' AND t.is_repeat = 0 ORDER BY t.id", parts))
        found = conn.execute("SELECT id, status FROM exceptions WHERE group_key = ? AND id != ? ORDER BY id DESC LIMIT 1",
                             (proposed, exception_id)).fetchone()
        twin = dict(found) if found else None
    preview = None
    if exc["status"] == "AWAITING_SME" and exc.get("category_code") == "E01" and proposed:
        try:
            plan = service.build_clear_plan(conn, row, proposed)
            marks = ",".join("?" * len(plan.transaction_ids))
            preview = {"ok": True, "total": money(plan.total_minor, exc.get("currency_exponent")),
                       "lines": _lines(conn.execute(f"SELECT {LINE_COLUMNS} FROM transactions t WHERE t.id IN ({marks}) "
                                                    "ORDER BY t.id", plan.transaction_ids))}
        except service.ClearRefused as why:
            preview = {"ok": False, "reason": str(why)}
    decisions = [dict(r) for r in conn.execute(
        "SELECT decided_at, decision, responder, comment, revision_no FROM approvals "
        "WHERE subject_type = 'EXCEPTION' AND subject_id = ? ORDER BY id", (exception_id,))]
    audit = [dict(r) for r in conn.execute(
        "SELECT at, event_type, actor_type, actor, details_json FROM audit_events WHERE correlation_id = ? ORDER BY id",
        (exc["correlation_id"],))]
    return {"exception": exc, "evidence": evidence, "lines": lines, "candidate_lines": candidate_lines, "twin": twin,
            "preview": preview, "decisions": decisions, "audit": audit,
            "reason_help": REASON_HELP.get(exc["rule_reason"], "")}


def held_lines(conn) -> list[dict[str, Any]]:
    return _lines(conn.execute(
        f"SELECT {LINE_COLUMNS}, t.source_reason_code FROM transactions t WHERE t.effective_status = 'HELD' "
        "AND t.is_repeat = 0 ORDER BY t.id"))


def event_types(conn) -> list[str]:
    return [r[0] for r in conn.execute("SELECT DISTINCT event_type FROM audit_events ORDER BY 1")]


def audit_events(conn, event_type: str | None = None, correlation_id: str | None = None, limit: int = 100):
    sql, args = "SELECT at, event_type, actor_type, actor, correlation_id, details_json FROM audit_events", []
    where = []
    if event_type:
        where.append("event_type = ?")
        args.append(event_type)
    if correlation_id:
        where.append("correlation_id = ?")
        args.append(correlation_id.strip())
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC LIMIT ?"
    args.append(int(limit))
    out = []
    for row in conn.execute(sql, args):
        item = dict(row)
        item["details"] = (item.pop("details_json") or "")[:300]
        out.append(item)
    return out


def find_lines(conn, text: str) -> list[dict[str, Any]]:
    text = (text or "").strip()
    if not text:
        return []
    return _lines(conn.execute(
        f"SELECT {LINE_COLUMNS} FROM transactions t WHERE t.document_number = ? OR CAST(t.id AS TEXT) = ? ORDER BY t.id",
        (text, text)))


def line_history(conn, transaction_id: int) -> dict[str, list[dict[str, Any]]]:
    return {
        "status_history": [dict(r) for r in conn.execute(
            "SELECT at, from_status, to_status, reason, actor FROM status_history WHERE transaction_id = ? ORDER BY id",
            (transaction_id,))],
        "decisions": [dict(r) for r in conn.execute(
            "SELECT decided_at, decision, responder, comment FROM approvals WHERE subject_type = 'HELD' "
            "AND subject_id = ? ORDER BY id", (transaction_id,))],
    }


# ---------------------------------------------------------------------------- evaluation results (screen 5)
def eval_results(root) -> dict[str, dict[str, Any]]:
    """The latest saved evaluation result per mode ('mock', 'live'), if any."""
    found: dict[str, dict[str, Any]] = {}
    for mode in ("mock", "live"):
        path = Path(root) / "data" / "eval" / f"latest_{mode}.json"
        if path.is_file():
            try:
                found[mode] = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                continue
    return found


def eval_spend(root) -> float:
    """Total cost of every saved live evaluation run (these never appear in the app's own cost ledger)."""
    total = 0.0
    for path in (Path(root) / "data" / "eval").glob("run_live_*.json"):
        try:
            total += float(json.loads(path.read_text(encoding="utf-8")).get("cost_usd") or 0)
        except (ValueError, TypeError):
            continue
    return round(total, 6)


def _cell(item: dict[str, Any] | None) -> str:
    if item is None:
        return "-"
    text = str(item.get("answer_category") or "none")
    proposed = (item.get("answer_group_key") or "").split("|")[-1]
    if proposed:
        text += f" -> {proposed}"
    return f"{text} ({'ok' if item.get('ok') else 'WRONG'})"


def eval_compare(results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per hard case with the expected answer and what each model answered."""
    rows: dict[tuple, dict[str, Any]] = {}
    for mode in ("mock", "live"):
        for item in (results.get(mode) or {}).get("items", []):
            if item.get("set") != "hard":
                continue
            key = (item["case"], tuple(item.get("documents") or []))
            expected = item["expected_category"]
            if item.get("expected_group_key"):
                expected += " -> " + item["expected_group_key"].split("|")[-1]
            row = rows.setdefault(key, {"case": item["case"], "tags": ", ".join(item.get("tags") or []),
                                        "expected": expected, "mock": "-", "live": "-"})
            row[mode] = _cell(item)
    return list(rows.values())


def eval_tags(results: dict[str, dict[str, Any]]) -> list[dict[str, str]]:
    tags = sorted({t for r in results.values() for t in (r.get("summary") or {}).get("by_tag", {})})
    rows = []
    for tag in tags:
        row = {"tag": tag}
        for mode in ("mock", "live"):
            part = ((results.get(mode) or {}).get("summary") or {}).get("by_tag", {}).get(tag)
            row[mode] = f"{part['ok']}/{part['total']}" if part else "-"
        rows.append(row)
    return rows
