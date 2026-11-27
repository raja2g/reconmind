"""Create the database (if needed) and load the YAML configuration into it.

Usage:
    python scripts/seed_config.py              create tables and seed config
    python scripts/seed_config.py --reset      delete the database first (not in prod)

Purpose:
    One command that prepares a ready-to-use empty database for development.

Concepts used:
    * Thin command-line script: all logic lives in the package, so it is testable.
    * argparse for options, exit codes for success (0) and failure (1 or 2).
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

from reconmind.db.connection import connect, init_db
from reconmind.db.seed import ConfigError, seed_config
from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.settings import SettingsError, get_settings

logger = logging.getLogger("reconmind.scripts.seed_config")


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse command-line options.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        The parsed options.
    """
    parser = argparse.ArgumentParser(description="Create the database and seed configuration.")
    parser.add_argument("--config-dir", type=Path, default=None, help="Folder with the YAML files")
    parser.add_argument("--reset", action="store_true", help="Delete the database file first")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    """Run the script.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        Exit code: 0 success, 1 configuration file error, 2 invalid settings or refused reset.
    """
    args = parse_args(argv)
    try:
        settings = get_settings()
    except SettingsError as error:
        print("Invalid settings:", *error.problems, sep="\n  - ", file=sys.stderr)
        return 2

    configure_logging(settings.log_level, settings.log_dir, settings.log_to_file)
    config_dir = args.config_dir or settings.base_dir / "config"

    with correlation_scope():
        if args.reset:
            if settings.app_env == "prod":
                logger.error("Refusing to delete the database when APP_ENV=prod")
                return 2
            for suffix in ("", "-wal", "-shm"):
                target = Path(str(settings.db_path) + suffix)
                if target.exists():
                    target.unlink()
                    logger.warning("Deleted %s", target)

        conn = connect(settings.db_path)
        try:
            init_db(conn)
            counts = seed_config(conn, config_dir)
        except ConfigError as error:
            logger.error("Config problem: %s", error)
            return 1
        finally:
            conn.close()
        logger.info("Database ready at %s with config %s", settings.db_path, counts)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
