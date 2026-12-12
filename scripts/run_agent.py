"""Run the agent on one exception and print a summary.

    python scripts/run_agent.py <exception_id> [--instruction "text"] [--loop 0] [--no-graph]

Uses the settings in .env (LLM_MODE mock is free; live spends from the OpenAI budget). Writes nothing to the ledger.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("exception_id", type=int)
    parser.add_argument("--instruction", default="")
    parser.add_argument("--loop", type=int, default=0)
    parser.add_argument("--no-graph", action="store_true", help="use the plain sequential runner")
    options = parser.parse_args()

    from reconmind.agent.deps import make_deps
    from reconmind.agent.graph import run_agent
    from reconmind.db.connection import connect
    from reconmind.settings import get_settings

    settings = get_settings()
    conn = connect(settings.db_path)
    try:
        deps = make_deps(settings, conn)
        state = run_agent(deps, options.exception_id, options.instruction, options.loop, use_graph=not options.no_graph)
    finally:
        conn.close()

    summary = {
        "exception_id": options.exception_id,
        "engine": state.get("engine"),
        "route": state.get("route"),
        "status": state.get("status"),
        "final": state.get("final"),
        "tool_calls": state.get("tool_calls"),
        "policy_sources": (state.get("policy") or {}).get("sources"),
        "problems": state.get("problems"),
        "cost_usd": state.get("cost_usd"),
        "llm_mode": settings.llm_mode,
        "mcp_mode_used": getattr(deps.mcp_client, "last_mode_used", None),
    }
    print(json.dumps(summary, indent=2, default=str))
    return 0 if state.get("route") == "AWAITING_SME" else 1


if __name__ == "__main__":
    raise SystemExit(main())
