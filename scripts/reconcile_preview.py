"""Preview what a reconciliation run would do. Dry run: nothing is written.

Usage:
    python scripts/reconcile_preview.py             summary
    python scripts/reconcile_preview.py --verbose   also list every exception

Purpose:
    See the matches that would be cleared and the exceptions that would be raised before
    you run ``scripts/reconcile.py``.

Exit codes:
    0 success, 2 invalid settings.
"""

from __future__ import annotations

import argparse
import logging
import sys
from collections import Counter

from reconmind.db.connection import connect, init_db
from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.rules.money import format_money
from reconmind.rules.reconcile import plan_reconciliation
from reconmind.settings import SettingsError, get_settings

logger = logging.getLogger("reconmind.scripts.reconcile_preview")


def main(argv: list[str] | None = None) -> int:
    """Run the preview.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description="Preview a reconciliation run (dry run).")
    parser.add_argument("--verbose", action="store_true", help="List every exception")
    args = parser.parse_args(argv)
    try:
        settings = get_settings()
    except SettingsError as error:
        print("Invalid settings:", *error.problems, sep="\n  - ", file=sys.stderr)
        return 2
    configure_logging(settings.log_level, settings.log_dir, settings.log_to_file)

    with correlation_scope():
        conn = connect(settings.db_path)
        try:
            init_db(conn)
            plan = plan_reconciliation(conn)
        finally:
            conn.close()

    by_type = Counter(m.match_type for m in plan.matches)
    rows = sum(len(m.tx_ids) for m in plan.matches)
    print(f"Open lines considered: {len(plan.lines)} in {len(plan.results)} groups")
    print(f"Matches to clear: {len(plan.matches)} ({rows} rows) {dict(by_type)}")
    print(f"Exceptions to raise or keep: {len(plan.specs)}")
    for reason, count in sorted(Counter(s.rule_reason for s in plan.specs).items()):
        print(f"  {reason:<24}{count}")
    if args.verbose:
        for match in plan.matches:
            exponent = match.lease_units[0].currency_exponent
            amount = format_money(match.amount_minor, exponent, match.currency)
            print(f"  MATCH {match.match_type:<17}{amount:>16}  {match.group_key}")
        for spec in plan.specs:
            diff = "n/a" if spec.diff_minor is None else format_money(
                spec.diff_minor, spec.currency_exponent or 0, spec.currency or "")
            print(f"  EXC   {spec.rule_reason:<24}{str(spec.suggested_category):<5}{diff:>16}  {spec.group_key}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
