"""Run the agent on every exception and print one table.

Copy to scripts/run_agent_all.py and run:
    python scripts/run_agent_all.py                 # all exceptions
    python scripts/run_agent_all.py --limit 5
    python scripts/run_agent_all.py --yes           # required when LLM_MODE=live (spends budget)

Each run adds a row to agent_runs (the cost ledger), as run_agent.py does. The exceptions table is not changed.
"""
from __future__ import annotations

import argparse
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--yes", action="store_true", help="confirm spending when LLM_MODE=live")
    options = parser.parse_args()

    from reconmind.agent.deps import make_deps
    from reconmind.agent.graph import run_agent
    from reconmind.db.connection import connect
    from reconmind.settings import get_settings

    settings = get_settings()
    if settings.llm_mode == "live" and not options.yes:
        print("LLM_MODE is live: this spends from the OpenAI budget. Run again with --yes to confirm.")
        return 2

    conn = connect(settings.db_path)
    try:
        ids = [row[0] for row in conn.execute("SELECT * FROM exceptions ORDER BY 1")]
        if options.limit:
            ids = ids[: options.limit]
        if not ids:
            print("No exceptions found. Run seed_config.py, import_file.py and reconcile.py first.")
            return 1
        deps = make_deps(settings, conn)
        print(f"llm_mode={settings.llm_mode}  mcp_mode={settings.mcp_mode}  exceptions={len(ids)}\n")
        print(f"{'id':>4}  {'route':<13} {'cat':<13} {'conf':>5} {'score':>5} {'tools':>5}  flags")
        routes: Counter = Counter()
        categories: Counter = Counter()
        flags_seen: Counter = Counter()
        total = Decimal("0")
        for exception_id in ids:
            state = run_agent(deps, exception_id)
            final = state.get("final") or {}
            flags = final.get("flags") or state.get("flags") or []
            routes[state.get("route")] += 1
            categories[final.get("category_code")] += 1
            flags_seen.update(flags)
            total += Decimal(state.get("cost_usd") or "0")
            print(f"{exception_id:>4}  {str(state.get('route')):<13} {str(final.get('category_code')):<13} "
                  f"{final.get('confidence') if final else '-':>5} {final.get('score') if final else '-':>5} "
                  f"{state.get('tool_calls', 0):>5}  {','.join(flags) or '-'}")
            if state.get("problems"):
                print(f"      problems: {state['problems']}")
    finally:
        conn.close()

    print(f"\nroutes:     {dict(routes)}")
    print(f"categories: {dict(categories)}")
    print(f"flags:      {dict(flags_seen) or 'none'}")
    print(f"cost this run: {total} USD")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
