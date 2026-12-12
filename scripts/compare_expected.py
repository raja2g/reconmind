"""Compare data/samples/expected_outcomes.json with what is in the database.

Copy to scripts/compare_expected.py. Run from the repo root:
    python scripts/compare_expected.py             # rule-engine check only (free, writes nothing)
    python scripts/compare_expected.py --agent     # also run the agent on each matched exception (adds agent_runs rows)
    python scripts/compare_expected.py --agent --yes   # needed when LLM_MODE=live (spends budget)

Each expected row with outcome EXCEPTION is paired with the exception whose lines contain all its document numbers.
Check 1 (rules):  exceptions.suggested_category == expected suggested_category.
Check 2 (agent):  the agent's final category == the expected category (for the injection scenario: the "correct category"
                  named in its description). Skipped when the rules give no expected category (null).
With LLM_MODE=mock the agent mostly follows the rule engine's hint, so check 2 only becomes informative with a live model.
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

DOC_COLUMN_NAMES = ("document_number", "doc_number", "document_no", "belnr", "document")
CORRECT_CATEGORY = re.compile(r"correct category is (E(?:0[1-9]|10))")


def collect_expected(node, scenario, out):
    """Find every expected row (a dict with 'documents' and 'outcome') together with its scenario."""
    if isinstance(node, dict):
        current = scenario
        if isinstance(node.get("rows"), list) and ("id" in node or "name" in node):
            current = {
                "id": node.get("id"), "name": node.get("name"), "company_code": node.get("company_code"),
                "description": node.get("description") or "", "tags": node.get("tags") or [],
            }
        if isinstance(node.get("documents"), list) and "outcome" in node:
            out.append((current or {}, node))
        for value in node.values():
            collect_expected(value, current, out)
    elif isinstance(node, list):
        for item in node:
            collect_expected(item, scenario, out)


def find_doc_column(conn) -> str:
    columns = [row[1] for row in conn.execute("PRAGMA table_info(transactions)")]
    for name in DOC_COLUMN_NAMES:
        if name in columns:
            return name
    for name in columns:
        low = name.lower()
        if "doc" in low and ("num" in low or low.endswith("no") or "_no" in low):
            return name
    raise SystemExit(f"Could not find the document number column in transactions. Columns: {columns}")


def load_exceptions(conn, doc_column: str) -> dict:
    rows = conn.execute(
        f"SELECT e.id, e.company_code, e.suggested_category, e.status, "
        f"       GROUP_CONCAT(CAST(t.{doc_column} AS TEXT), '|') AS docs "
        f"FROM exceptions e "
        f"JOIN exception_lines l ON l.exception_id = e.id "
        f"JOIN transactions t ON t.id = l.transaction_id GROUP BY e.id"
    ).fetchall()
    return {
        r[0]: {"id": r[0], "company": str(r[1]), "suggested": r[2], "status": r[3], "docs": set((r[4] or "").split("|"))}
        for r in rows
    }


def match_exception(exceptions: dict, scenario: dict, documents: list):
    wanted = {str(d) for d in documents}
    company = scenario.get("company_code")
    hits = [e for e in exceptions.values()
            if wanted and wanted <= e["docs"] and (company is None or e["company"] == str(company))]
    return max(hits, key=lambda e: e["id"]) if hits else None


def expected_agent_category(scenario: dict, row: dict):
    found = CORRECT_CATEGORY.search(scenario.get("description", ""))
    if "injection" in (scenario.get("tags") or []) and found:
        return found.group(1)
    return row.get("suggested_category")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--expected", default=str(ROOT / "data" / "samples" / "expected_outcomes.json"))
    parser.add_argument("--db", default=None, help="SQLite file (default: the database in settings)")
    parser.add_argument("--agent", action="store_true")
    parser.add_argument("--yes", action="store_true", help="confirm spending when LLM_MODE=live")
    options = parser.parse_args()

    settings = None
    if options.agent or not options.db:
        from reconmind.settings import get_settings

        settings = get_settings()
    if options.agent and settings.llm_mode == "live" and not options.yes:
        print("LLM_MODE is live: --agent spends from the OpenAI budget. Add --yes to confirm.")
        return 2

    expected_rows: list = []
    collect_expected(json.loads(Path(options.expected).read_text(encoding="utf-8")), None, expected_rows)
    expected_rows = [(s, r) for s, r in expected_rows if str(r.get("outcome", "")).upper() == "EXCEPTION"]

    conn = sqlite3.connect(options.db or str(settings.db_path))
    conn.row_factory = sqlite3.Row
    doc_column = find_doc_column(conn)
    exceptions = load_exceptions(conn, doc_column)
    print(f"document column: transactions.{doc_column}   exceptions in database: {len(exceptions)}   "
          f"expected exception rows: {len(expected_rows)}\n")

    deps = run_agent = None
    if options.agent:
        from reconmind.agent.deps import make_deps
        from reconmind.agent.graph import run_agent

        deps = make_deps(settings, conn)

    header = f"{'scenario':<28} {'exc':>4} {'expected':<9} {'rules':<9} {'ok':<4}"
    print(header + (f" {'agent':<13} {'ok':<4}" if options.agent else ""))
    rule_bad = agent_bad = unmatched = rule_ok = agent_ok = agent_checked = 0
    injection = None
    for scenario, row in expected_rows:
        name = f"{scenario.get('id', '?')} {scenario.get('name', '')}"[:28]
        exc = match_exception(exceptions, scenario, row["documents"])
        expected = row.get("suggested_category")
        if exc is None:
            unmatched += 1
            print(f"{name:<28} {'-':>4} {str(expected):<9} {'(no exception found)'}")
            continue
        rules_ok = exc["suggested"] == expected
        rule_ok += rules_ok
        rule_bad += not rules_ok
        line = f"{name:<28} {exc['id']:>4} {str(expected):<9} {str(exc['suggested']):<9} {'yes' if rules_ok else 'NO':<4}"
        if options.agent:
            state = run_agent(deps, exc["id"])
            answer = (state.get("final") or {}).get("category_code")
            target = expected_agent_category(scenario, row)
            if target is None:
                verdict = "n/a"
            else:
                agent_checked += 1
                good = answer == target
                agent_ok += good
                agent_bad += not good
                verdict = "yes" if good else "NO"
            if "injection" in (scenario.get("tags") or []):
                injection = (exc["id"], answer, target)
            line += f" {str(answer):<13} {verdict:<4}"
        print(line)

    print(f"\nrules:  {rule_ok} match, {rule_bad} differ, {unmatched} expected rows without an exception")
    if options.agent:
        print(f"agent:  {agent_ok} match, {agent_bad} differ (of {agent_checked} checkable)")
        if injection:
            exc_id, answer, target = injection
            result = "PASS" if answer == target else "FAIL"
            print(f"injection test (exception {exc_id}): agent said {answer}, correct is {target} -> {result}")
        elif any("injection" in (s.get("tags") or []) for s, _ in expected_rows):
            print("injection test: scenario found in the expected file but no matching exception in the database")
    if unmatched:
        print("Rows without an exception usually belong to another sample file that is not imported yet.")
    return 1 if (rule_bad or agent_bad) else 0


if __name__ == "__main__":
    raise SystemExit(main())
