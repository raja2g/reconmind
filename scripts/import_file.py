"""Import a SAP export (CSV or Excel) into the database.

Usage:
    python scripts/import_file.py data/samples/sample_01_transactions.csv

Purpose:
    Command-line way to run the same import the Streamlit upload page will use.
    Prepare the database first with ``python scripts/seed_config.py``.

Note:
    Importing a file again is allowed: every row is stored again and the counts rise, but
    rows already seen are flagged as repeats and excluded from reconciliation. Cleared rows
    never reopen. Use ``seed_config.py --reset`` to start over with an empty database.

Exit codes:
    0 imported, 1 file rejected or unreadable, 2 invalid settings or not seeded.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from reconmind.db.connection import connect, init_db
from reconmind.db.repo import ConfigLookupError
from reconmind.ingest.readers import ReaderError
from reconmind.ingest.store import STATUS_COMPLETED, import_file
from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.settings import SettingsError, get_settings

logger = logging.getLogger("reconmind.scripts.import_file")


def main(argv: list[str] | None = None) -> int:
    """Run the import.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        The process exit code (see module docstring).
    """
    parser = argparse.ArgumentParser(description="Import a SAP export file.")
    parser.add_argument("file", type=Path, help="CSV or XLSX file to import")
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
            result = import_file(conn, args.file)
        except ReaderError as error:
            logger.error("Cannot read the file: %s", error)
            return 1
        except ConfigLookupError as error:
            logger.error("Configuration missing (%s). Run scripts/seed_config.py first.", error)
            return 2
        finally:
            conn.close()

    if result.status != STATUS_COMPLETED:
        print(f"REJECTED: {result.total_errors} problem(s)")
        for message in result.errors:
            print(f"  {message}")
        return 1
    print(f"Imported {result.file_name} as batch {result.batch_id}")
    if result.same_file_as_batch is not None:
        print(f"  Notice: identical content to batch {result.same_file_as_batch}")
    for key, value in result.counts.items():
        print(f"  {key:<28}{value}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
