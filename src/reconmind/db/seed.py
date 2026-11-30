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
from decimal import Decimal, InvalidOperation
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
CATALOG_FILE = "exception_catalog.yaml"
PRICES_FILE = "llm_prices.yaml"
VALID_ACTIONS = ("PostPL", "WaitDocs", "ReportCoE")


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


def _seed_catalog(conn: sqlite3.Connection, config_dir: Path) -> int:
    """Upsert the exception catalog (E01 to E10). Returns the number of entries processed."""
    entries = _load_list(config_dir, CATALOG_FILE, "catalog")
    for i, e in enumerate(entries, start=1):
        _require(
            e, ("code", "name", "signals", "detectable", "force_sme", "default_action",
                "base_evidence"), CATALOG_FILE, i)
        action = str(e["default_action"]).strip()
        if action not in VALID_ACTIONS:
            raise ConfigError(f"{CATALOG_FILE} entry {i}: default_action {action!r} not in {VALID_ACTIONS}")
        evidence = e["base_evidence"]
        if isinstance(evidence, bool) or not isinstance(evidence, (int, float)) or not 0 <= evidence <= 1:
            raise ConfigError(f"{CATALOG_FILE} entry {i}: base_evidence must be a number from 0 to 1")
        conn.execute(
            "INSERT INTO config_exception_catalog (code, name, signals, detectable, force_sme, "
            "default_action, expected_comment, base_evidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT (code) DO UPDATE SET name = excluded.name, signals = excluded.signals, "
            "detectable = excluded.detectable, force_sme = excluded.force_sme, "
            "default_action = excluded.default_action, "
            "expected_comment = excluded.expected_comment, base_evidence = excluded.base_evidence",
            (normalize_code(e["code"]), str(e["name"]).strip(), str(e["signals"]).strip(),
             _as_flag(e["detectable"]), _as_flag(e["force_sme"]), action,
             str(e.get("expected_comment", "")).strip(), float(evidence)),
        )
    return len(entries)


def _seed_llm_prices(conn: sqlite3.Connection, config_dir: Path) -> int:
    """Upsert LLM prices (USD per million tokens). Returns the number of entries processed."""
    entries = _load_list(config_dir, PRICES_FILE, "prices")
    for i, e in enumerate(entries, start=1):
        _require(e, ("model", "input_per_million", "output_per_million"), PRICES_FILE, i)
        values = []
        for name in ("input_per_million", "output_per_million"):
            try:
                number = Decimal(str(e[name]))
            except InvalidOperation:
                raise ConfigError(f"{PRICES_FILE} entry {i}: {name} is not a number") from None
            if number < 0:
                raise ConfigError(f"{PRICES_FILE} entry {i}: {name} must not be negative")
            values.append(str(number))
        conn.execute(
            "INSERT INTO config_llm_prices (model, input_per_million, output_per_million, "
            "verified_on) VALUES (?, ?, ?, ?) ON CONFLICT (model) DO UPDATE SET "
            "input_per_million = excluded.input_per_million, "
            "output_per_million = excluded.output_per_million, verified_on = excluded.verified_on",
            (str(e["model"]).strip(), values[0], values[1], str(e.get("verified_on", ""))),
        )
    return len(entries)


def seed_config(conn: sqlite3.Connection, config_dir: Path) -> dict[str, int]:
    """Load all six configuration files into the database in one transaction.

    If any file is invalid, nothing is written.

    Args:
        conn: An open connection whose schema already exists.
        config_dir: Folder containing the YAML files.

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
            "catalog": _seed_catalog(conn, config_dir),
            "llm_prices": _seed_llm_prices(conn, config_dir),
        }
    logger.info("Config seeded from %s: %s", config_dir, counts)
    return counts
