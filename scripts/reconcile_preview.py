"""Preview the exact matches in the database. Dry run: nothing is written.

Usage:
    python scripts/reconcile_preview.py             summary
    python scripts/reconcile_preview.py --verbose   also list groups with leftovers

Purpose:
    See what the rule engine finds today (Day 5: reversal pairs and exact 1:1 pairs).
    Netting, cross-assignment matches and auto-clearing arrive on Day 6.

Exit codes:
    0 success, 2 invalid settings.
"""

from __future__ import annotations

import argparse
import logging
import sys

from reconmind.db.connection import connect, init_db
from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.rules.money import format_money
from reconmind.rules.matcher import match_all
from reconmind.rules.scope import load_open_lines
from reconmind.settings import SettingsError, get_settings

logger = logging.getLogger("reconmind.scripts.reconcile_preview")


def main(argv: list[str] | None = None) -> int:
    """Run the preview.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        The process exit code.
    """
    parser = argparse.ArgumentParser(description="Preview exact matches (dry run).")
    parser.add_argument("--verbose", action="store_true", help="List groups with leftovers")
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
            lines = load_open_lines(conn)
            results = match_all(lines)
        finally:
            conn.close()

    matches = [m for r in results for m in r.matches]
    leftovers = [r for r in results if r.has_leftovers]
    print(f"Open lines eligible for reconciliation: {len(lines)} in {len(results)} groups")
    print(f"Exact 1:1 matches: {len(matches)}")
    print(f"Groups fully matched: {len(results) - len(leftovers)}")
    print(f"Groups with leftovers (Day 6 turns these into netting or exceptions): {len(leftovers)}")
    for match in matches:
        amount = format_money(match.amount_minor, match.lease_units[0].currency_exponent, match.currency)
        print(f"  MATCH {match.group_key}  documents {', '.join(match.documents)}  {amount}")
    if args.verbose:
        for result in leftovers:
            left = [u.document_number for u in result.residual_lease + result.residual_invoice]
            rev = [u.document_number for u in result.reversal_units]
            print(f"  LEFT  {result.group_key}  unmatched={left} reversal={rev} problem={result.problem}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
