"""Run the reconciliation: clear exact matches and create, revise or resolve exceptions.

Usage:
    python scripts/reconcile.py

Purpose:
    The rule engine's real run. Exact matches are cleared (Reason Code CLR in the
    application database), everything else becomes an exception for the agent and the SME.
    Running it again on unchanged data changes nothing. Preview first with
    ``scripts/reconcile_preview.py``.

Exit codes:
    0 success, 1 the run failed and was rolled back, 2 invalid settings or not seeded.
"""

from __future__ import annotations

import logging
import sys

from reconmind.db.connection import connect, init_db
from reconmind.db.repo import ConfigLookupError
from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.rules.reconcile import run_reconciliation
from reconmind.settings import SettingsError, get_settings

logger = logging.getLogger("reconmind.scripts.reconcile")


def main() -> int:
    """Run the reconciliation and print a summary.

    Returns:
        The process exit code (see module docstring).
    """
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
            summary = run_reconciliation(conn)
        except ConfigLookupError as error:
            logger.error("Configuration missing (%s). Run scripts/seed_config.py first.", error)
            return 2
        except Exception:
            logger.exception("Reconciliation failed and was rolled back")
            return 1
        finally:
            conn.close()

    print(f"Reconciliation run {summary.run_id}")
    print(f"  lines considered      {summary.lines_considered} in {summary.groups} groups")
    print(f"  matches cleared       {sum(summary.matches_by_type.values())} {summary.matches_by_type}")
    print(f"  rows cleared          {summary.rows_cleared}")
    print(f"  exceptions created    {summary.exceptions_created}")
    print(f"  exceptions revised    {summary.exceptions_revised}")
    print(f"  exceptions unchanged  {summary.exceptions_unchanged}")
    print(f"  exceptions suppressed {summary.exceptions_suppressed}")
    print(f"  exceptions resolved   {summary.exceptions_resolved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
