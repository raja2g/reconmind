"""Command-line entry point: ``python -m reconmind``.

Purpose:
    Prove that settings and logging work end to end. Later steps will start the
    database and the application from here.

Concepts used:
    * ``__main__.py`` makes a package runnable with ``python -m``.
    * Return codes: 0 means success, 2 means a configuration error.

Used by:
    You, from the terminal, and later by the Streamlit launcher script.
"""

from __future__ import annotations

import logging
import sys

from reconmind import __version__
from reconmind.logging_setup import configure_logging, correlation_scope
from reconmind.settings import SettingsError, get_settings

logger = logging.getLogger(__name__)


def main() -> int:
    """Load settings, configure logging and log a startup summary.

    Returns:
        Process exit code: 0 on success, 2 when the settings are invalid.
    """
    try:
        settings = get_settings()
    except SettingsError as error:
        print("ReconMind cannot start. Fix these settings:", file=sys.stderr)
        for problem in error.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 2

    configure_logging(
        level=settings.log_level,
        log_dir=settings.log_dir,
        to_file=settings.log_to_file,
    )
    with correlation_scope():
        logger.info("ReconMind AI %s starting (env=%s)", __version__, settings.app_env)
        logger.info("Settings: %s", settings.describe())
        logger.info("Step 1 check passed: settings and logging are working")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
