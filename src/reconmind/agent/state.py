"""The data that flows through the agent graph. Everything here is JSON-serialisable (needed for checkpoints on Day 11)."""
from __future__ import annotations

from typing import Any, TypedDict

ROUTE_SME = "AWAITING_SME"
ROUTE_ERROR = "ERROR"
ROUTE_BUDGET = "BUDGET_STOP"
ROUTE_NOT_FOUND = "NOT_FOUND"

STATUS_SUCCESS = "SUCCESS"
STATUS_INVALID = "INVALID_OUTPUT"
STATUS_ERROR = "ERROR"
STATUS_BUDGET_STOP = "BUDGET_STOP"
STATUS_NOT_FOUND = "NOT_FOUND"


class AgentState(TypedDict, total=False):
    exception_id: int
    sme_instruction: str
    loop: int
    agent_input: dict[str, Any]
    flags: list[str]
    tool_calls: int
    policy: dict[str, Any]
    tool_findings: list[dict[str, Any]]
    netting: dict[str, dict[str, Any]]
    status: str
    analysis: dict[str, Any] | None
    problems: list[str]
    attempts: int
    cost_usd: str
    run_ids: list[int]
    final: dict[str, Any] | None
    route: str
    engine: str
