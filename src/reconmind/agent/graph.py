"""The LangGraph wiring, plus a plain sequential runner that uses the same nodes (used by tests and as a fallback)."""
from __future__ import annotations

from typing import Any

from reconmind.agent.deps import AgentDeps
from reconmind.agent.nodes import after_load, make_nodes
from reconmind.agent.state import AgentState

LINEAR_AFTER_LOAD = ("retrieve_policy", "investigate", "classify", "verify_netting", "validate", "route")


def run_pipeline(deps: AgentDeps, state: dict[str, Any]) -> dict[str, Any]:
    nodes = make_nodes(deps)
    current = dict(state)
    current.update(nodes["load_exception"](current))
    order = LINEAR_AFTER_LOAD if after_load(current) == "retrieve_policy" else ("route",)
    for name in order:
        current.update(nodes[name](current))
    return current


def build_graph(deps: AgentDeps, checkpointer: Any = None):
    """Compile the LangGraph graph. ``checkpointer`` is used by Day 11 (interrupt and resume)."""
    from langgraph.graph import END, START, StateGraph

    nodes = make_nodes(deps)
    graph = StateGraph(AgentState)
    for name, fn in nodes.items():
        graph.add_node(name, fn)
    graph.add_edge(START, "load_exception")
    graph.add_conditional_edges("load_exception", after_load,
                                {"retrieve_policy": "retrieve_policy", "route": "route"})
    graph.add_edge("retrieve_policy", "investigate")
    graph.add_edge("investigate", "classify")
    graph.add_edge("classify", "verify_netting")
    graph.add_edge("verify_netting", "validate")
    graph.add_edge("validate", "route")
    graph.add_edge("route", END)
    return graph.compile(checkpointer=checkpointer) if checkpointer is not None else graph.compile()


def run_agent(deps: AgentDeps, exception_id: int, sme_instruction: str = "", loop: int = 0,
              use_graph: bool = True) -> dict[str, Any]:
    """Analyse one exception. Returns the final state (see agent.state.AgentState)."""
    state = {"exception_id": exception_id, "sme_instruction": sme_instruction, "loop": loop}
    if use_graph:
        try:
            import langgraph  # noqa: F401
        except ImportError:
            use_graph = False
    if use_graph:
        result = dict(build_graph(deps).invoke(state))
        result["engine"] = "langgraph"
    else:
        result = run_pipeline(deps, state)
        result["engine"] = "pipeline"
    return result
