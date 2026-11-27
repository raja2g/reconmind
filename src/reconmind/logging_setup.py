"""Central logging configuration for ReconMind AI.

Purpose:
    Configure Python's standard ``logging`` once, at startup, so every module can
    simply write ``logger = logging.getLogger(__name__)`` and log.

Concepts used (good interview topics):
    * Logger hierarchy: ``reconmind.rules.matcher`` is a child of ``reconmind``;
      handlers on the root logger receive records from all of them.
    * Handlers and formatters: one console handler plus a rotating file handler.
    * Filters: add a correlation ID to every line and redact secrets.
    * ``contextvars``: a per-task variable, so the correlation ID follows one
      exception case through function calls without passing it as an argument.
    * Idempotent setup: calling ``configure_logging`` twice does not duplicate lines.

Finance example:
    When the SME asks "why was exception EX-17 classified as E03?", you search the
    log for its correlation ID and see import, matching, agent calls and approval in
    order. The same ID is stored in the audit table.

Used by:
    ``reconmind.__main__`` now; the app entry point and every later module use the
    loggers this module configures.
"""

from __future__ import annotations

import contextvars
import logging
import logging.handlers
import re
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

logger = logging.getLogger(__name__)

LOG_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s | cid=%(correlation_id)s | %(message)s"
LOG_FILE_NAME = "reconmind.log"
MAX_LOG_BYTES = 1_000_000
BACKUP_COUNT = 3

_HANDLER_MARK = "_reconmind_owned"
_NOISY_LIBRARIES = ("httpx", "httpcore", "openai", "urllib3", "chromadb")
_NO_CORRELATION = "-"

_correlation_id: contextvars.ContextVar[str] = contextvars.ContextVar(
    "reconmind_correlation_id", default=_NO_CORRELATION
)

# Defence in depth: even if code logs a key by mistake, these patterns mask it.
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"sk-[A-Za-z0-9_\-]{8,}"), "sk-***"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{8,}"), r"\1***"),
)


def redact(message: str) -> str:
    """Mask API keys and bearer tokens in a text.

    Args:
        message: Text that is about to be logged.

    Returns:
        The same text with secret-looking values replaced by ``***``.
    """
    for pattern, replacement in _SECRET_PATTERNS:
        message = pattern.sub(replacement, message)
    return message


class CorrelationIdFilter(logging.Filter):
    """Attach the current correlation ID to every log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Set ``record.correlation_id`` and keep the record.

        Args:
            record: The log record being processed.

        Returns:
            Always True, because this filter enriches records and never drops them.
        """
        record.correlation_id = _correlation_id.get()
        return True


class RedactionFilter(logging.Filter):
    """Mask secrets in the final log message."""

    def filter(self, record: logging.LogRecord) -> bool:
        """Replace secret-looking values in the record's message.

        Args:
            record: The log record being processed.

        Returns:
            Always True. The record is kept, with secrets masked.
        """
        original = record.getMessage()
        cleaned = redact(original)
        if cleaned != original:
            record.msg = cleaned
            record.args = ()
        return True


def new_correlation_id() -> str:
    """Create a new unique correlation ID.

    Returns:
        A UUID4 string such as ``"3f2b...-..."``.
    """
    return str(uuid.uuid4())


def get_correlation_id() -> str:
    """Return the correlation ID active in the current context, or ``"-"``."""
    return _correlation_id.get()


@contextmanager
def correlation_scope(correlation_id: str | None = None) -> Iterator[str]:
    """Run a block of code under one correlation ID.

    The previous ID is restored when the block ends, even after an error.

    Args:
        correlation_id: ID to use. A new one is generated when omitted.

    Yields:
        The correlation ID active inside the block.
    """
    active = correlation_id or new_correlation_id()
    token = _correlation_id.set(active)
    try:
        yield active
    finally:
        _correlation_id.reset(token)


def reset_logging() -> None:
    """Remove and close every handler added by ``configure_logging``.

    Handlers that other tools installed (for example pytest) are left untouched.
    """
    root = logging.getLogger()
    for handler in list(root.handlers):
        if getattr(handler, _HANDLER_MARK, False):
            root.removeHandler(handler)
            handler.close()


def configure_logging(
    level: str = "INFO",
    log_dir: Path | None = None,
    to_file: bool = True,
    console: bool = True,
) -> None:
    """Configure console and rotating-file logging for the whole application.

    Safe to call more than once: earlier handlers from this function are replaced.

    Args:
        level: Minimum level name such as "DEBUG" or "INFO".
        log_dir: Folder for ``reconmind.log``. Required when ``to_file`` is True.
        to_file: Write a rotating log file (about 1 MB, 3 backups).
        console: Also write to the console.

    Raises:
        ValueError: If the level name is unknown or ``log_dir`` is missing.
    """
    numeric_level = logging.getLevelNamesMapping().get(level.upper())
    if numeric_level is None:
        raise ValueError(f"Unknown log level: {level!r}")
    if to_file and log_dir is None:
        raise ValueError("log_dir is required when to_file is True")

    reset_logging()
    formatter = logging.Formatter(LOG_FORMAT)
    handlers: list[logging.Handler] = []
    if console:
        handlers.append(logging.StreamHandler())
    if to_file and log_dir is not None:
        log_dir.mkdir(parents=True, exist_ok=True)
        handlers.append(
            logging.handlers.RotatingFileHandler(
                log_dir / LOG_FILE_NAME,
                maxBytes=MAX_LOG_BYTES,
                backupCount=BACKUP_COUNT,
                encoding="utf-8",
            )
        )

    root = logging.getLogger()
    root.setLevel(numeric_level)
    for handler in handlers:
        handler.setFormatter(formatter)
        # Filters sit on handlers, not loggers: logger filters do not apply to
        # records that arrive from child loggers.
        handler.addFilter(CorrelationIdFilter())
        handler.addFilter(RedactionFilter())
        setattr(handler, _HANDLER_MARK, True)
        root.addHandler(handler)

    for name in _NOISY_LIBRARIES:
        logging.getLogger(name).setLevel(max(numeric_level, logging.WARNING))
    logger.debug("Logging configured: level=%s file=%s console=%s", level, to_file, console)
