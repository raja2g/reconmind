"""Generate the synthetic sample files and the expected-outcomes labels.

Usage:
    python scripts/generate_sample_data.py                 default seed 42
    python scripts/generate_sample_data.py --seed 7        a different dataset

Purpose:
    Rebuild data/samples/ and docs/sample_data_scenarios.md reproducibly. The same
    seed always gives the same CSV files and labels.

Concepts used:
    * Thin command-line script; the logic lives in ``reconmind.synthetic``.
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path

from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.settings import SettingsError, get_settings
from reconmind.synthetic.generator import DEFAULT_SEED, generate_all

logger = logging.getLogger("reconmind.scripts.generate_sample_data")


def main(argv: list[str] | None = None) -> int:
    """Run the generator.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        Exit code: 0 on success, 2 when the settings are invalid.
    """
    parser = argparse.ArgumentParser(description="Generate synthetic SAP sample data.")
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--out-dir", type=Path, default=None, help="Default: data/samples")
    parser.add_argument("--docs-dir", type=Path, default=None, help="Default: docs")
    args = parser.parse_args(argv)

    try:
        settings = get_settings()
    except SettingsError as error:
        print("Invalid settings:", *error.problems, sep="\n  - ")
        return 2
    configure_logging(settings.log_level, settings.log_dir, settings.log_to_file)

    out_dir = args.out_dir or settings.data_dir / "samples"
    docs_dir = args.docs_dir or settings.base_dir / "docs"
    with correlation_scope():
        paths = generate_all(out_dir, seed=args.seed, docs_dir=docs_dir)
        logger.info("Generated %d files in %s (seed %d)", len(paths), out_dir, args.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
