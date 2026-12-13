"""Evaluate the agent on the golden set (hard cases) and on the sample exceptions.

    python scripts/run_eval.py --mode mock              # free
    python scripts/run_eval.py --mode live --yes        # spends a few cents (capped, see --budget)
    python scripts/run_eval.py --mode both --yes

It builds a separate throwaway database (your demo database is not touched), imports the sample file and the golden
cases, reconciles, runs the agent on every exception, scores the answers and saves data/eval/latest_<mode>.json.
A live run also needs the confirmation flag --yes, and refuses to start if its spending cap cannot be applied.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--mode", choices=["mock", "live", "both"], default="mock")
    parser.add_argument("--budget", type=float, default=0.50, help="spending cap in USD for a live run (default 0.50)")
    parser.add_argument("--yes", action="store_true", help="confirm that a live run spends money")
    parser.add_argument("--cases", default="", help="only these hard cases, e.g. H06,H08,H09 (no baseline; the run is saved "
                                                    "as partial and does not replace the latest full result)")
    options = parser.parse_args()

    from reconmind.evaluation.runner import EvaluationError, run_evaluation

    modes = ["mock", "live"] if options.mode == "both" else [options.mode]
    only = {c.strip().upper() for c in options.cases.split(",") if c.strip()}
    if "live" in modes and not options.yes:
        print(f"A live run spends up to ${options.budget:.2f} of the OpenAI budget. Add --yes to confirm.")
        return 2
    try:
        for mode in modes:
            print(f"\n=== {mode} ===")
            run_evaluation(ROOT, mode, options.budget, only_cases=only or None)
    except EvaluationError as exc:
        print(f"not run: {exc}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
