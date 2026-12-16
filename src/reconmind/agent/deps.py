"""Everything the agent nodes need from the outside, in one place (and easy to fake in tests)."""
from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

MAX_TOOL_CALLS = 4
MIN_CONFIDENCE = 0.5


@dataclass
class AgentDeps:
    conn: Any
    llm: Any                                    # an LLMClient (mock, replay or live)
    config: Any                                 # AnalysisConfig
    policy_call: Callable[[str, dict], Any]     # (tool_name, arguments) -> result; usually McpToolClient.call_tool
    max_tool_calls: int = MAX_TOOL_CALLS
    min_confidence: float = MIN_CONFIDENCE
    build_input: Callable[..., dict] | None = None    # defaults to ai.messages.build_agent_input
    analyze: Callable[..., Any] | None = None         # defaults to ai.analyze.analyze_exception
    mcp_client: Any = None                            # kept so scripts can report which mode answered


def make_deps(settings: Any, conn: Any, *, max_tool_calls: int = MAX_TOOL_CALLS,
              min_confidence: float = MIN_CONFIDENCE) -> AgentDeps:
    """Wire the real components from Settings."""
    from reconmind.ai.analyze import load_analysis_config
    from reconmind.ai.llm_client import build_llm_client
    from reconmind.ai.mcp_client import McpToolClient

    client = McpToolClient.from_settings(settings)
    return AgentDeps(
        conn=conn,
        llm=build_llm_client(settings, conn),
        config=load_analysis_config(conn, settings),
        policy_call=client.call_tool,
        max_tool_calls=max_tool_calls,
        min_confidence=min_confidence,
        mcp_client=client,
    )
