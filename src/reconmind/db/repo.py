"""Read helpers for configuration stored in the database.

Purpose:
    Give the rest of the application simple, named functions instead of scattered
    SQL. More repository functions (transactions, exceptions) are added on later days.

Concepts used:
    * Repository pattern: SQL lives in one layer, business code calls functions.
    * Parameterised queries (``?``): values are never pasted into the SQL text,
      which prevents SQL injection.
    * Explicit errors for missing configuration instead of silent defaults.

Finance example:
    The matcher asks ``get_currency_exponent(conn, "JPY")`` and gets 0, so yen
    amounts are compared without decimals; for EUR it gets 2.

Used by:
    The rule engine (Day 5 onward), ingestion (Day 3) and the tests.
"""

from __future__ import annotations

import logging
import sqlite3

from reconmind.normalize import normalize_code, normalize_company_code, normalize_gl_account

logger = logging.getLogger(__name__)

_TRUE_WORDS = frozenset({"1", "true", "yes", "on"})
_FALSE_WORDS = frozenset({"0", "false", "no", "off"})


class ConfigLookupError(LookupError):
    """Raised when a required configuration value is not in the database."""


def get_active_matrix(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return every active company and GL scenario.

    Args:
        conn: An open connection.

    Returns:
        Rows with company_code, gl_account and amount_column, ordered for stable output.
    """
    return conn.execute(
        "SELECT company_code, gl_account, amount_column FROM config_matrix "
        "WHERE active = 1 ORDER BY company_code, gl_account"
    ).fetchall()


def get_scenario(
    conn: sqlite3.Connection, company_code: object, gl_account: object
) -> sqlite3.Row | None:
    """Return the active scenario for a company and GL pair, or None if out of scope.

    Args:
        conn: An open connection.
        company_code: Company code in any raw form (4 or "0004").
        gl_account: GL account number.

    Returns:
        The matching row, or None when the pair is not configured or not active.
    """
    return conn.execute(
        "SELECT company_code, gl_account, amount_column FROM config_matrix "
        "WHERE company_code = ? AND gl_account = ? AND active = 1",
        (normalize_company_code(company_code), normalize_gl_account(gl_account)),
    ).fetchone()


def get_doctype_roles(conn: sqlite3.Connection) -> dict[tuple[str, str], str]:
    """Return a mapping of (company_code, document_type) to role for active entries.

    Args:
        conn: An open connection.

    Returns:
        Dictionary such as ``{("1001", "AB"): "LEASING"}``.
    """
    rows = conn.execute(
        "SELECT company_code, doc_type, role FROM config_doctype WHERE active = 1"
    ).fetchall()
    return {(r["company_code"], r["doc_type"]): r["role"] for r in rows}


def get_currency_exponent(conn: sqlite3.Connection, currency: object) -> int:
    """Return the number of decimal places for a currency.

    Args:
        conn: An open connection.
        currency: ISO currency code, for example "EUR".

    Returns:
        The exponent (2 for EUR, 0 for JPY).

    Raises:
        ConfigLookupError: If the currency is not configured.
    """
    code = normalize_code(currency)
    row = conn.execute(
        "SELECT exponent FROM config_currency WHERE currency = ?", (code,)
    ).fetchone()
    if row is None:
        raise ConfigLookupError(f"Currency {code!r} is not configured")
    return int(row["exponent"])


def get_currency_exponents(conn: sqlite3.Connection) -> dict[str, int]:
    """Return the decimal places of every configured currency.

    Args:
        conn: An open connection.

    Returns:
        Dictionary such as ``{"EUR": 2, "JPY": 0}``.
    """
    rows = conn.execute("SELECT currency, exponent FROM config_currency").fetchall()
    return {r["currency"]: int(r["exponent"]) for r in rows}


def get_param(conn: sqlite3.Connection, key: str) -> str:
    """Return a configuration parameter as text.

    Args:
        conn: An open connection.
        key: Parameter name, for example "netting_max_lines_per_side".

    Returns:
        The stored value.

    Raises:
        ConfigLookupError: If the parameter does not exist.
    """
    row = conn.execute("SELECT value FROM config_params WHERE key = ?", (key,)).fetchone()
    if row is None:
        raise ConfigLookupError(f"Parameter {key!r} is not configured")
    return str(row["value"])


def get_int_param(conn: sqlite3.Connection, key: str) -> int:
    """Return a parameter converted to int.

    Raises:
        ConfigLookupError: If missing or not a whole number.
    """
    raw = get_param(conn, key)
    try:
        return int(raw)
    except ValueError as error:
        raise ConfigLookupError(f"Parameter {key!r} is not an integer: {raw!r}") from error


def get_float_param(conn: sqlite3.Connection, key: str) -> float:
    """Return a parameter converted to float.

    Raises:
        ConfigLookupError: If missing or not a number.
    """
    raw = get_param(conn, key)
    try:
        return float(raw)
    except ValueError as error:
        raise ConfigLookupError(f"Parameter {key!r} is not a number: {raw!r}") from error


def get_bool_param(conn: sqlite3.Connection, key: str) -> bool:
    """Return a parameter converted to bool (true/false, yes/no, 1/0, on/off).

    Raises:
        ConfigLookupError: If missing or not a recognisable boolean.
    """
    raw = get_param(conn, key).strip().lower()
    if raw in _TRUE_WORDS:
        return True
    if raw in _FALSE_WORDS:
        return False
    raise ConfigLookupError(f"Parameter {key!r} is not a boolean: {raw!r}")


def get_transaction_counts(conn: sqlite3.Connection) -> dict[str, object]:
    """Count stored transactions for the dashboards.

    "Stored" counts every row ever imported, repeats included. "Unique" counts each
    business row once. The status breakdown uses unique rows only.

    Args:
        conn: An open connection.

    Returns:
        A dictionary with stored, unique, repeats and by_status (status to count).
    """
    stored = conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0]
    unique = conn.execute("SELECT COUNT(*) FROM transactions WHERE is_repeat = 0").fetchone()[0]
    rows = conn.execute(
        "SELECT effective_status, COUNT(*) AS n FROM transactions "
        "WHERE is_repeat = 0 GROUP BY effective_status"
    ).fetchall()
    return {
        "stored": stored,
        "unique": unique,
        "repeats": stored - unique,
        "by_status": {r["effective_status"]: r["n"] for r in rows},
    }


def get_catalog(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """Return the exception catalog (E01 to E10), ordered by code.

    Args:
        conn: An open connection.

    Returns:
        Rows with code, name, signals, detectable, force_sme, default_action,
        expected_comment and base_evidence.
    """
    return conn.execute("SELECT * FROM config_exception_catalog ORDER BY code").fetchall()
