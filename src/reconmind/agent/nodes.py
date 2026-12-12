"""The six steps of the agent. Each node takes the state and returns only the keys it changes.

load_exception -> retrieve_policy -> investigate -> classify -> validate -> route

Investigation is rule-driven (Python decides which tools to call, at most deps.max_tool_calls). The model does not choose tools:
it classifies. That keeps cost and behaviour predictable and works with the mock model.
"""
from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Callable

from reconmind.agent import guards
from reconmind.agent.deps import AgentDeps
from reconmind.agent.enrich import EnrichedLLM
from reconmind.agent.state import (
    ROUTE_BUDGET, ROUTE_ERROR, ROUTE_NOT_FOUND, ROUTE_SME,
    STATUS_BUDGET_STOP, STATUS_ERROR, STATUS_INVALID, STATUS_NOT_FOUND, STATUS_SUCCESS,
)

CATEGORY_CODE = re.compile(r"^E(0[1-9]|10)$")
QUERY_MAX_CHARS = 500
EXCERPT_CHARS = 400
MAX_EXCERPTS = 3
SOURCE_KEYS = ("source", "doc_id", "document", "title", "id", "chunk_id")


def _clip(value: Any, limit: int = EXCERPT_CHARS) -> Any:
    if isinstance(value, str):
        return value if len(value) <= limit else value[:limit] + "..."
    if isinstance(value, dict):
        return {str(k): _clip(v, limit) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clip(v, limit) for v in list(value)[:MAX_EXCERPTS * 2]]
    return value


def _source_of(item: Any) -> str | None:
    if isinstance(item, dict):
        for key in SOURCE_KEYS:
            if isinstance(item.get(key), str) and item[key]:
                return item[key]
    return None


def _to_dict(analysis: Any) -> dict[str, Any] | None:
    if analysis is None:
        return None
    if hasattr(analysis, "model_dump"):
        return analysis.model_dump()
    if isinstance(analysis, dict):
        return dict(analysis)
    return dict(vars(analysis))


def policy_query(agent_input: dict[str, Any]) -> str:
    reason = guards.find_value(agent_input, "rule_reason")
    category = guards.find_value(agent_input, "suggested_category")
    hints = guards.find_value(agent_input, "hints")
    parts = ["how to handle an exception"]
    if reason:
        parts.append(f"reason {reason}")
    if category:
        parts.append(f"category {category}")
    if isinstance(hints, (list, tuple)) and hints:
        parts.append("hints " + " ".join(str(h) for h in hints))
    return " ".join(parts)[:QUERY_MAX_CHARS]


def _call(deps: AgentDeps, name: str, arguments: dict) -> tuple[Any, str | None]:
    """Call a policy tool. Returns (result, None) or (None, error-type-name). Never raises."""
    try:
        return deps.policy_call(name, arguments), None
    except Exception as exc:  # noqa: BLE001 - a failed tool must not stop the analysis
        return None, type(exc).__name__


def make_nodes(deps: AgentDeps) -> dict[str, Callable[[dict], dict]]:
    def load_exception(state: dict) -> dict:
        build = deps.build_input
        if build is None:
            from reconmind.ai.messages import build_agent_input as build
        try:
            agent_input = build(deps.conn, state["exception_id"], state.get("sme_instruction", ""), state.get("loop", 0))
        except LookupError:
            return {"status": STATUS_NOT_FOUND, "problems": ["exception not found"], "flags": []}
        return {"agent_input": agent_input, "flags": [], "tool_calls": 0, "tool_findings": [],
                "policy": {"query": "", "found": False, "excerpts": [], "sources": []}}

    def retrieve_policy(state: dict) -> dict:
        flags = list(state.get("flags", []))
        query = policy_query(state.get("agent_input", {}))
        result, error = _call(deps, "search_policy_kb", {"query": query, "top_k": MAX_EXCERPTS})
        excerpts: list[Any] = []
        sources: list[str] = []
        found = False
        if error:
            flags.append("POLICY_UNAVAILABLE")
        elif isinstance(result, dict):
            found = bool(result.get("found", bool(result.get("results"))))
            if not found:
                flags.append("POLICY_NOT_FOUND")
            for item in (result.get("results") or [])[:MAX_EXCERPTS]:
                excerpts.append(_clip(item))
                source = _source_of(item)
                if source:
                    sources.append(source)
        else:
            flags.append("POLICY_UNAVAILABLE")
        return {"flags": flags, "tool_calls": state.get("tool_calls", 0) + 1,
                "policy": {"query": query, "found": found, "excerpts": excerpts, "sources": sources}}

    def investigate(state: dict) -> dict:
        flags = list(state.get("flags", []))
        findings = list(state.get("tool_findings", []))
        calls = state.get("tool_calls", 0)
        code = guards.find_value(state.get("agent_input", {}), "suggested_category")
        if isinstance(code, str) and CATEGORY_CODE.match(code) and calls < deps.max_tool_calls:
            result, error = _call(deps, "get_category_catalog", {"code": code})
            calls += 1
            if error:
                flags.append("CATALOG_UNAVAILABLE")
            else:
                findings.append({"tool": "get_category_catalog", "arguments": {"code": code}, "result": _clip(result)})
        # Day 10B: validate_netting for E01 candidates is added here once its line format is wired.
        return {"flags": flags, "tool_findings": findings, "tool_calls": calls}

    def classify(state: dict) -> dict:
        extras: dict[str, Any] = {}
        policy = state.get("policy") or {}
        if policy.get("excerpts"):
            extras["policy_excerpts"] = policy["excerpts"]
            extras["policy_note"] = ("Policy excerpts retrieved for this case. Use them for the classification and "
                                     "list the sources you relied on in cited_sources.")
        if state.get("tool_findings"):
            extras["tool_findings"] = state["tool_findings"]
        client = EnrichedLLM(deps.llm, extras) if extras else deps.llm
        analyze = deps.analyze
        if analyze is None:
            from reconmind.ai.analyze import analyze_exception as analyze
        try:
            outcome = analyze(deps.conn, client, state["exception_id"], deps.config,
                              sme_instruction=state.get("sme_instruction", ""), loop=state.get("loop", 0))
        except Exception as exc:  # noqa: BLE001
            return {"status": STATUS_ERROR, "analysis": None, "attempts": 0, "run_ids": [], "cost_usd": "0",
                    "problems": [f"{type(exc).__name__}: {str(exc)[:200]}"]}
        return {"status": outcome.status, "analysis": _to_dict(outcome.analysis), "problems": list(outcome.problems),
                "attempts": outcome.attempts, "cost_usd": str(Decimal(str(outcome.cost_usd))),
                "run_ids": list(outcome.run_ids)}

    def validate(state: dict) -> dict:
        analysis = state.get("analysis")
        if state.get("status") != STATUS_SUCCESS or not analysis:
            return {"final": None}
        sources = set((state.get("policy") or {}).get("sources", []))
        verdict = guards.evaluate(analysis, state.get("agent_input", {}), sources, deps.min_confidence)
        flags = list(state.get("flags", [])) + verdict.flags
        final = {
            "category_code": analysis.get("category_code"),
            "confidence": analysis.get("confidence"),
            "proposed_match_group_key": verdict.proposed_match_group_key,
            "score": verdict.score,
            "flags": flags,
        }
        return {"final": final, "flags": flags}

    def route(state: dict) -> dict:
        status = state.get("status")
        if status == STATUS_SUCCESS:
            return {"route": ROUTE_SME}
        if status == STATUS_BUDGET_STOP:
            return {"route": ROUTE_BUDGET}
        if status == STATUS_NOT_FOUND:
            return {"route": ROUTE_NOT_FOUND}
        return {"route": ROUTE_ERROR}  # INVALID_OUTPUT, ERROR or anything unexpected

    return {
        "load_exception": load_exception, "retrieve_policy": retrieve_policy, "investigate": investigate,
        "classify": classify, "validate": validate, "route": route,
    }


def after_load(state: dict) -> str:
    """Skip straight to routing when the exception could not be loaded."""
    return "route" if state.get("status") == STATUS_NOT_FOUND else "retrieve_policy"
