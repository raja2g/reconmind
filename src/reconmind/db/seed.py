"""Load the YAML configuration files into the configuration tables.

Purpose:
    Business settings (which company and GL pairs are reconciled, which document
    types play which role, currency decimals, thresholds) live in readable YAML
    files that you can review and change. This module copies them into SQLite so
    the rule engine reads one consistent source.

Concepts used (good interview topics):
    * Idempotent seeding: running it twice gives the same result (UPSERT).
    * Configuration as data, not code: change a rule without touching Python.
    * Validate at the boundary and report all problems with the file name.
    * ``INSERT ... ON CONFLICT DO UPDATE`` (UPSERT).

Finance example:
    Adding a new company code to ``config/matrix.yaml`` and re-seeding makes the
    next reconciliation cover it. Seeding never deletes, so an entry removed from
    the file stays in the database until you set ``active: false``.

Used by:
    ``scripts/seed_config.py`` and the tests.
"""

from __future__ import annotations

import logging
import sqlite3
from pathlib import Path
from typing import Any

import yaml

from reconmind.db.connection import transaction
from reconmind.normalize import normalize_code, normalize_company_code, normalize_gl_account

logger = logging.getLogger(__name__)

VALID_ROLES = ("LEASING", "INVOICE", "CREDIT", "ADJUSTMENT", "GOODSRECEIPT")

MATRIX_FILE = "matrix.yaml"
DOCTYPES_FILE = "doctypes.yaml"
CURRENCIES_FILE = "currencies.yaml"
PARAMS_FILE = "params.yaml"


class ConfigError(ValueError):
    """Raised when a configuration file is missing or contains invalid entries."""


def _load_list(config_dir: Path, file_name: str, key: str) -> list[dict[str, Any]]:
    """Read one YAML file and return the list stored under ``key``.

    Args:
        config_dir: Folder holding the YAML files.
        file_name: Name of the file inside that folder.
        key: Top-level key whose value must be a list of mappings.

    Returns:
        The list of entries.

    Raises:
        ConfigError: If the file is missing, unreadable, or has the wrong shape.
    """
    path = config_dir / file_name
    if not path.is_file():
        raise ConfigError(f"Config file not found: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as error:
        raise ConfigError(f"{file_name}: invalid YAML ({error})") from error
    entries = data.get(key) if isinstance(data, dict) else None
    if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
        raise ConfigError(f"{file_name}: expected a top-level list named '{key}'")
    return entries


def _require(entry: dict[str, Any], names: tuple[str, ...], file_name: str, index: int) -> None:
    """Check that an entry has all required keys.

    Args:
        entry: One mapping from the YAML list.
        names: Keys that must be present.
        file_name: File name, used in the error message.
        index: Position of the entry (1-based), used in the error message.

    Raises:
        ConfigError: If any key is missing.
    """
    missing = [n for n in names if n not in entry]
    if missing:
        raise ConfigError(f"{file_name} entry {index}: missing {missing}")


def _as_flag(value: Any) -> int:
    """Convert a YAML boolean-like value to 0 or 1."""
    return 1 if bool(value) else 0


def _seed_matrix(conn: sqlite3.Connection, config_dir: Path) -> int:
    """Upsert the company and GL matrix. Returns the number of entries processed."""
    entries = _load_list(config_dir, MATRIX_FILE, "matrix")
    for i, e in enumerate(entries, start=1):
        _require(e, ("company_code", "gl_account", "amount_column"), MATRIX_FILE, i)
        column = str(e["amount_column"]).strip()
        if not column:
            raise ConfigError(f"{MATRIX_FILE} entry {i}: amount_column is empty")
        conn.execute(
            "INSERT INTO config_matrix (company_code, gl_account, amount_column, active) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT (company_code, gl_account) DO UPDATE SET "
            "amount_column = excluded.amount_column, active = excluded.active",
            (
                normalize_company_code(e["company_code"]),
                normalize_gl_account(e["gl_account"]),
                column,
                _as_flag(e.get("active", True)),
            ),
        )
    return len(entries)


def _seed_doctypes(conn: sqlite3.Connection, config_dir: Path) -> int:
    """Upsert document type roles. Returns the number of entries processed."""
    entries = _load_list(config_dir, DOCTYPES_FILE, "doctypes")
    for i, e in enumerate(entries, start=1):
        _require(e, ("company_code", "doc_type", "role"), DOCTYPES_FILE, i)
        role = normalize_code(e["role"])
        if role not in VALID_ROLES:
            raise ConfigError(f"{DOCTYPES_FILE} entry {i}: role {role!r} not in {VALID_ROLES}")
        conn.execute(
            "INSERT INTO config_doctype (company_code, doc_type, role, active) "
            "VALUES (?, ?, ?, ?) "
            "ON CONFLICT (company_code, doc_type) DO UPDATE SET "
            "role = excluded.role, active = excluded.active",
            (
                normalize_company_code(e["company_code"]),
                normalize_code(e["doc_type"]),
                role,
                _as_flag(e.get("active", True)),
            ),
        )
    return len(entries)


def _seed_currencies(conn: sqlite3.Connection, config_dir: Path) -> int:
    """Upsert currency decimal places. Returns the number of entries processed."""
    entries = _load_list(config_dir, CURRENCIES_FILE, "currencies")
    for i, e in enumerate(entries, start=1):
        _require(e, ("currency", "exponent"), CURRENCIES_FILE, i)
        exponent = e["exponent"]
        if isinstance(exponent, bool) or not isinstance(exponent, int) or not 0 <= exponent <= 4:
            raise ConfigError(f"{CURRENCIES_FILE} entry {i}: exponent must be an integer 0 to 4")
        conn.execute(
            "INSERT INTO config_currency (currency, exponent) VALUES (?, ?) "
            "ON CONFLICT (currency) DO UPDATE SET exponent = excluded.exponent",
            (normalize_code(e["currency"]), exponent),
        )
    return len(entries)


def _seed_params(conn: sqlite3.Connection, config_dir: Path) -> int:
    """Upsert named parameters. Returns the number of entries processed."""
    entries = _load_list(config_dir, PARAMS_FILE, "params")
    for i, e in enumerate(entries, start=1):
        _require(e, ("key", "value"), PARAMS_FILE, i)
        value = e["value"]
        text = str(value).lower() if isinstance(value, bool) else str(value)
        conn.execute(
            "INSERT INTO config_params (key, value, description) VALUES (?, ?, ?) "
            "ON CONFLICT (key) DO UPDATE SET "
            "value = excluded.value, description = excluded.description",
            (str(e["key"]).strip(), text, str(e.get("description", ""))),
        )
    return len(entries)


def seed_config(conn: sqlite3.Connection, config_dir: Path) -> dict[str, int]:
    """Load all four configuration files into the database in one transaction.

    If any file is invalid, nothing is written.

    Args:
        conn: An open connection whose schema already exists.
        config_dir: Folder containing the four YAML files.

    Returns:
        Number of entries processed per file, for example ``{"matrix": 5, ...}``.

    Raises:
        ConfigError: If a file is missing or an entry is invalid.
    """
    with transaction(conn):
        counts = {
            "matrix": _seed_matrix(conn, config_dir),
            "doctypes": _seed_doctypes(conn, config_dir),
            "currencies": _seed_currencies(conn, config_dir),
            "params": _seed_params(conn, config_dir),
        }
    logger.info("Config seeded from %s: %s", config_dir, counts)
    return counts
