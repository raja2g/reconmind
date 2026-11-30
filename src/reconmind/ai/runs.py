"""Record every LLM attempt in the ``agent_runs`` ledger.

Purpose:
    One row per attempt: what was sent, what came back, how many tokens, what it cost, how
    long it took, and whether it worked. The same ledger is the budget guard's source of
    truth and the audit evidence for every AI answer.

Concepts used:
    * Append-only evidence of AI behaviour (prompt version, model, input and output).
    * Money recorded per call, summed by the budget guard.

Used by:
    ``reconmind.ai.analyze``.
"""

from __future__ import annotations

import logging
import sqlite3
from decimal import Decimal

logger = logging.getLogger(__name__)

OUTCOME_SUCCESS = "SUCCESS"
OUTCOME_INVALID = "INVALID_OUTPUT"
OUTCOME_ERROR = "ERROR"
OUTCOME_BUDGET_STOP = "BUDGET_STOP"
_STORED_TEXT_LIMIT = 60_000


def record_agent_run(
    conn: sqlite3.Connection,
    *,
    exception_id: int,
    attempt: int,
    prompt_version: str,
    model: str,
    llm_mode: str,
    tokens_in: int,
    tokens_out: int,
    cost_usd: Decimal,
    latency_ms: int,
    outcome: str,
    input_text: str,
    output_text: str,
) -> int:
    """Insert one agent run and commit it.

    Args:
        conn: An open connection.
        exception_id: The exception that was analysed.
        attempt: Attempt number (1, 2, ...).
        prompt_version: Version label of the prompt.
        model: Model id (or "mock").
        llm_mode: "live", "replay" or "mock".
        tokens_in: Input tokens billed.
        tokens_out: Output tokens billed.
        cost_usd: Cost in USD (zero for cache hits, replay and mock).
        latency_ms: Duration of the call.
        outcome: SUCCESS, INVALID_OUTPUT, ERROR or BUDGET_STOP.
        input_text: The user message sent (stored cut to 60,000 characters).
        output_text: The raw reply or error text (cut to 60,000 characters).

    Returns:
        The id of the new row.
    """
    with conn:
        cursor = conn.execute(
            "INSERT INTO agent_runs (exception_id, attempt, prompt_version, model, llm_mode, "
            "tokens_in, tokens_out, cost_usd, latency_ms, outcome, input_json, output_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (exception_id, attempt, prompt_version, model, llm_mode, tokens_in, tokens_out,
             float(cost_usd), latency_ms, outcome, input_text[:_STORED_TEXT_LIMIT],
             output_text[:_STORED_TEXT_LIMIT]),
        )
    return int(cursor.lastrowid)
