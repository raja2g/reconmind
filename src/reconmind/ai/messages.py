"""Build the data the AI sees for one exception.

Purpose:
    Turn an exception row and its lines into one compact, deterministic JSON message: the
    exception facts, its lines, candidate counterpart lines, earlier matches and the
    category catalog. This is everything the model may use.

Concepts used (good interview topics):
    * Grounding: the model only sees facts from the database, so every number it cites can
      be checked against its input.
    * Untrusted text: SAP free text can contain anything, including instructions aimed at
      the model (prompt injection). Texts are clipped, stripped of control characters, and
      sent as plain data; the system prompt tells the model never to obey them.
    * Determinism: keys are sorted and amounts are decimal strings, so the same exception
      always produces the same message (which is what makes the cache work).
    * Bounded input: at most 6 candidate groups and a clipped text per line keep cost and
      noise down.

Finance example:
    For the exception "lease -750.00 EUR, no invoice", the message lists the lease line, one
    candidate group (a PO invoice of +750.00 whose text does not name the car), and the
    catalog. The model sees amounts as "-750.00", never as floats.

Used by:
    ``reconmind.ai.analyze``.
"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from typing import Any

from reconmind.db import repo
from reconmind.rules.money import minor_to_decimal

logger = logging.getLogger(__name__)

MAX_CANDIDATES = 6
MAX_HISTORY = 6
MAX_TEXT_CHARS = 200
MAX_LINES_PER_GROUP = 12
_CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


class ExceptionNotFound(LookupError):
    """Raised when an exception id does not exist."""


def clean_text(text: str) -> str:
    """Make a SAP text safe to show to the model: no control characters, clipped length.

    Args:
        text: Raw SAP text.

    Returns:
        The cleaned text (at most 200 characters; longer text ends with "...").
    """
    text = _CONTROL_CHARS.sub(" ", text).strip()
    return text if len(text) <= MAX_TEXT_CHARS else text[: MAX_TEXT_CHARS - 3] + "..."


def _line_view(row: sqlite3.Row) -> dict[str, Any]:
    """Describe one transaction row for the model."""
    amount = minor_to_decimal(row["amount_minor"], row["currency_exponent"])
    return {
        "doc_no": row["document_number"],
        "doc_type": row["document_type"],
        "role": row["role"],
        "text": clean_text(row["text"]),
        "date": row["posting_date"],
        "period": row["posting_period"],
        "amount": format(amount, "f"),
        "currency": row["currency"],
    }


def _money(minor: int | None, exponent: int | None) -> str | None:
    """Format minor units as an exact decimal string, or None."""
    if minor is None or exponent is None:
        return None
    return format(minor_to_decimal(minor, exponent), "f")


def _exception_lines(conn: sqlite3.Connection, exception_id: int) -> list[sqlite3.Row]:
    """Return the transactions of an exception, in a fixed order."""
    return conn.execute(
        "SELECT t.* FROM exception_lines l JOIN transactions t ON t.id = l.transaction_id "
        "WHERE l.exception_id = ? ORDER BY t.posting_date, t.document_number, t.id",
        (exception_id,),
    ).fetchall()


def _candidate_groups(conn: sqlite3.Connection, candidates_json: str) -> list[dict[str, Any]]:
    """Return the open lines of each candidate counterpart group."""
    result = []
    for candidate in json.loads(candidates_json or "[]")[:MAX_CANDIDATES]:
        company, gl, assignment = candidate["group_key"].split("|", 2)
        rows = conn.execute(
            "SELECT * FROM transactions WHERE company_code = ? AND gl_account = ? "
            "AND assignment = ? AND effective_status = 'OPEN' AND is_repeat = 0 "
            "ORDER BY posting_date, document_number, id LIMIT ?",
            (company, gl, assignment, MAX_LINES_PER_GROUP),
        ).fetchall()
        result.append(
            {"group_key": candidate["group_key"], "basis": candidate["basis"],
             "lines": [_line_view(r) for r in rows]}
        )
    return result


def _history(conn: sqlite3.Connection, group_key: str) -> list[dict[str, Any]]:
    """Return earlier matches of the same assignment, newest first."""
    rows = conn.execute(
        "SELECT g.id, g.match_type, g.total_minor FROM match_groups g WHERE g.group_key = ? "
        "ORDER BY g.id DESC LIMIT ?",
        (group_key, MAX_HISTORY),
    ).fetchall()
    history = []
    for row in rows:
        docs = conn.execute(
            "SELECT document_number, currency_exponent FROM transactions WHERE match_group_id = ? "
            "ORDER BY document_number", (row["id"],)).fetchall()
        exponent = docs[0]["currency_exponent"] if docs else 2
        history.append({
            "match_type": row["match_type"],
            "documents": sorted({d["document_number"] for d in docs}),
            "amount": format(minor_to_decimal(row["total_minor"], exponent), "f"),
        })
    return history


def build_agent_input(
    conn: sqlite3.Connection, exception_id: int, sme_instruction: str = "", loop: int = 0
) -> dict[str, Any]:
    """Assemble everything the model may use for one exception.

    Args:
        conn: An open connection with seeded configuration.
        exception_id: Id of the exception.
        sme_instruction: Instruction from the SME for a re-analysis ("" the first time).
        loop: Number of re-analysis rounds already done.

    Returns:
        A JSON-serialisable dictionary (see the module docstring for the shape).

    Raises:
        ExceptionNotFound: If there is no exception with this id.
    """
    row = conn.execute("SELECT * FROM exceptions WHERE id = ?", (exception_id,)).fetchone()
    if row is None:
        raise ExceptionNotFound(f"Exception {exception_id} does not exist")
    exponent = row["currency_exponent"]
    return {
        "correlation_id": row["correlation_id"],
        "loop": loop,
        "sme_instruction": clean_text(sme_instruction),
        "exception": {
            "group_key": row["group_key"],
            "rule_reason": row["rule_reason"],
            "suggested_category": row["suggested_category"],
            "hints": [h for h in row["hints"].split(",") if h],
            "flags": [f for f in row["flags"].split(",") if f],
            "currency": row["currency"],
            "leasing_net": _money(row["leasing_net_minor"], exponent),
            "invoice_net": _money(row["invoice_net_minor"], exponent),
            "diff": _money(row["diff_minor"], exponent),
        },
        "lines": [_line_view(r) for r in _exception_lines(conn, exception_id)],
        "candidate_lines": _candidate_groups(conn, row["candidates_json"]),
        "history": _history(conn, row["group_key"]),
        "catalog": [
            {"code": c["code"], "name": c["name"], "signals": c["signals"],
             "detectable": bool(c["detectable"])}
            for c in repo.get_catalog(conn)
        ],
    }


def to_user_message(agent_input: dict[str, Any]) -> str:
    """Serialise the input deterministically (sorted keys, compact separators).

    Args:
        agent_input: The dictionary from ``build_agent_input``.

    Returns:
        The user message text.
    """
    return json.dumps(agent_input, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
