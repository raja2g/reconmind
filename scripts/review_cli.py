"""Review exceptions from the command line (a stand-in for the Day 12 screens).

    python scripts/review_cli.py queue                       # exceptions waiting for the SME
    python scripts/review_cli.py show 8                      # everything known about one exception
    python scripts/review_cli.py analyse 8                   # run the agent and save its result
    python scripts/review_cli.py analyse-new [--limit 5]     # analyse every exception still NEW
    python scripts/review_cli.py approve 8 --comment "ok"    # E01 with a valid key: clears both sides as SME
    python scripts/review_cli.py reject 8 --comment "wrong contract"
    python scripts/review_cli.py info 8 --instruction "the contract number is in the PO text"
    python scripts/review_cli.py held                        # held lines (reason code other than blank or CLR)
    python scripts/review_cli.py held-decide 12 RELEASE_OPEN|MARK_CLEARED|KEEP_HELD

Add --reviewer "Name" to any command to type a name; otherwise the Windows login name is used.
With LLM_MODE=live, commands that run the agent need --yes (they spend budget).
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _json(text):
    try:
        return json.loads(text) if text else {}
    except ValueError:
        return {}


def show(conn, exception_id: int) -> int:
    row = conn.execute("SELECT * FROM exceptions WHERE id = ?", (exception_id,)).fetchone()
    if row is None:
        print(f"exception {exception_id} not found")
        return 1
    for key in ("id", "status", "group_key", "rule_reason", "suggested_category", "category_code", "confidence",
                "evidence_score", "final_score", "proposed_group_key", "loop_count", "sme_instruction", "close_reason",
                "revision_no"):
        print(f"{key:<20} {row[key]}")
    print(f"{'rationale':<20} {row['rationale']}")
    details = _json(row["evidence_json"])
    for key in ("flags", "policy_sources", "cited_sources", "netting", "raw_proposed_match_group_key", "problems"):
        if details.get(key):
            print(f"{key:<20} {json.dumps(details[key], default=str)}")
    for item in details.get("evidence") or []:
        print(f"  evidence [{'+' if item.get('supports') else '-'}] {item.get('fact')}")
    print("\nlines:")
    for line in conn.execute(
        "SELECT t.id, t.document_number, t.document_type, t.role, t.assignment, t.amount_minor, t.currency, "
        "t.effective_status, t.cleared_by FROM exception_lines l JOIN transactions t ON t.id = l.transaction_id "
        "WHERE l.exception_id = ?", (exception_id,)):
        print("  " + " | ".join(str(line[k]) for k in line.keys()))
    print("\ndecisions:")
    for decision in conn.execute(
        "SELECT decided_at, decision, responder, comment FROM approvals WHERE subject_type = 'EXCEPTION' "
        "AND subject_id = ? ORDER BY id", (exception_id,)):
        print("  " + " | ".join(str(decision[k]) for k in decision.keys()))
    return 0


def main() -> int:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--reviewer", default=None, help="type a name instead of the Windows login")
    common.add_argument("--yes", action="store_true", help="confirm spending when LLM_MODE=live")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    q = sub.add_parser("queue", parents=[common]); q.add_argument("--status", default="AWAITING_SME")
    s = sub.add_parser("show", parents=[common]); s.add_argument("id", type=int)
    a = sub.add_parser("analyse", parents=[common]); a.add_argument("id", type=int)
    n = sub.add_parser("analyse-new", parents=[common]); n.add_argument("--limit", type=int, default=0)
    for name in ("approve", "reject"):
        p = sub.add_parser(name, parents=[common]); p.add_argument("id", type=int); p.add_argument("--comment", default="")
    i = sub.add_parser("info", parents=[common]); i.add_argument("id", type=int)
    i.add_argument("--instruction", required=True); i.add_argument("--no-rerun", action="store_true")
    sub.add_parser("held", parents=[common])
    h = sub.add_parser("held-decide", parents=[common]); h.add_argument("transaction_id", type=int)
    h.add_argument("decision", choices=["RELEASE_OPEN", "MARK_CLEARED", "KEEP_HELD"]); h.add_argument("--comment", default="")
    options = parser.parse_args()

    from reconmind.db.connection import connect
    from reconmind.review import service
    from reconmind.review.identity import reviewer_identity
    from reconmind.settings import get_settings

    settings = get_settings()
    conn = connect(settings.db_path)
    name, source = reviewer_identity(options.reviewer)
    try:
        if options.command == "queue":
            rows = service.queue(conn, options.status)
            print(f"{options.status}: {len(rows)}")
            for r in rows:
                print(f"  {r['id']:>4}  {r['rule_reason']:<22} {str(r['category_code']):<13} "
                      f"conf {r['confidence']} score {r['final_score']} rounds {r['loop_count']}  {r['group_key']}")
            return 0
        if options.command == "show":
            return show(conn, options.id)
        if options.command == "held":
            rows = service.held_rows(conn)
            print(f"held lines: {len(rows)}")
            for r in rows:
                print("  " + " | ".join(str(r[k]) for k in r.keys()))
            return 0
        if options.command == "held-decide":
            service.held_decision(conn, options.transaction_id, options.decision, name, options.comment, source)
            print(f"{options.decision} recorded for transaction {options.transaction_id} by {name} ({source})")
            return 0
        if options.command == "approve":
            result = service.approve(conn, options.id, name, options.comment, source)
            print(f"approved by {name} ({source}). category {result.category_code}")
            if result.cleared_transaction_ids:
                print(f"cleared transactions {result.cleared_transaction_ids} in match group {result.match_group_id}")
            if result.resolved_exception_ids:
                print(f"also resolved exceptions {result.resolved_exception_ids}")
            return 0
        if options.command == "reject":
            service.reject(conn, options.id, name, options.comment, source)
            print(f"rejected by {name} ({source}); the lines stay open")
            return 0

        # commands that run the agent
        if settings.llm_mode == "live" and not options.yes:
            print("LLM_MODE is live: this spends from the OpenAI budget. Add --yes to confirm.")
            return 2
        from reconmind.agent.deps import make_deps

        deps = make_deps(settings, conn)
        if options.command == "info":
            round_no = service.request_info(conn, options.id, name, options.instruction, source)
            print(f"round {round_no} requested by {name} ({source})")
            if options.no_rerun:
                return 0
            ids = [options.id]
        elif options.command == "analyse":
            ids = [options.id]
        else:  # analyse-new
            ids = [r["id"] for r in service.queue(conn, "NEW")]
            if options.limit:
                ids = ids[: options.limit]
            print(f"analysing {len(ids)} exceptions")
        for exception_id in ids:
            outcome, state = service.analyse_and_save(conn, deps, exception_id)
            final = state.get("final") or {}
            print(f"  {exception_id:>4} {outcome:<11} {final.get('category_code')} conf {final.get('confidence')} "
                  f"score {final.get('score')} flags {final.get('flags')}")
        return 0
    except service.DecisionError as exc:
        print(f"not done: {exc}")
        return 1
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
