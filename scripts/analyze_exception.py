"""Ask the AI (or the rule-based mock) to analyse one exception.

Usage:
    python scripts/analyze_exception.py 3
    python scripts/analyze_exception.py 3 --instruction "The invoice is for a concluded contract (E05)"

Purpose:
    Try the AI layer on a real exception from your database. With LLM_MODE=mock (the
    default) no key is needed and nothing is spent. With LLM_MODE=live the budget guard
    applies. The analysis is printed and logged in agent_runs; no data is changed.

Exit codes:
    0 success, 1 the analysis failed, 2 invalid settings or not seeded.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys

from reconmind.ai.analyze import analyze_exception, load_analysis_config
from reconmind.ai.budget import BudgetGuard, PriceNotConfigured
from reconmind.ai.llm_client import LLMNotConfiguredError, build_llm_client
from reconmind.ai.messages import ExceptionNotFound
from reconmind.db.connection import connect, init_db
from reconmind.db.repo import ConfigLookupError
from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.settings import SettingsError, get_settings

logger = logging.getLogger("reconmind.scripts.analyze_exception")


def main(argv: list[str] | None = None) -> int:
    """Run the analysis.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        The process exit code (see module docstring).
    """
    parser = argparse.ArgumentParser(description="Analyse one exception with the AI layer.")
    parser.add_argument("exception_id", type=int)
    parser.add_argument("--instruction", default="", help="SME instruction for a re-analysis")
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
            config = load_analysis_config(conn, settings)
            client = build_llm_client(settings, conn)
            outcome = analyze_exception(conn, client, args.exception_id, config,
                                        sme_instruction=args.instruction)
            spent = BudgetGuard(conn, config.budget_limit_usd).spent_usd()
        except (ExceptionNotFound, ConfigLookupError, PriceNotConfigured, LLMNotConfiguredError) as error:
            logger.error("%s", error)
            return 2
        finally:
            conn.close()

    print(f"Exception {outcome.exception_id}: {outcome.status} "
          f"(mode {config.llm_mode}, attempts {outcome.attempts}, cost {outcome.cost_usd} USD)")
    if outcome.analysis is not None:
        data = outcome.analysis.model_dump() if hasattr(outcome.analysis, "model_dump") else outcome.analysis
        print(json.dumps(data, indent=2))
    else:
        print("Problems:", *outcome.problems, sep="\n  - ")
    if config.llm_mode == "live":
        print(f"Live spend so far: {spent} of {config.budget_limit_usd} USD")
    return 0 if outcome.status == "SUCCESS" else 1


if __name__ == "__main__":
    raise SystemExit(main())
