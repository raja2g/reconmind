"""Turn raw file rows into validated ``ImportRow`` objects, or a list of clear errors.

Purpose:
    Apply every business rule about what a valid row is: required columns, parseable
    amounts and dates, known currency, and the status rules (out of scope, cleared,
    held, open). A file is accepted only if every row is valid.

Concepts used (good interview topics):
    * Validate at the boundary: nothing unchecked reaches the database.
    * Collect all errors, not just the first, so the user fixes the file once.
    * Configuration-driven rules: the amount column, document roles and currency
      decimals come from the database config, not from code.
    * Frozen dataclass as a typed contract between ingestion and storage. (Pydantic
      is used for the AI outputs on Day 7; the idea, a typed validated object, is
      the same.)

Finance example:
    Company 1003 is configured to match on "Amount in Document Currency", so this
    module reads that column for its rows and ignores the local-currency decoy.

Used by:
    ``reconmind.ingest.fingerprint`` and ``reconmind.ingest.store``.
"""

from __future__ import annotations

import logging
import sqlite3
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from reconmind.db import repo
from reconmind.ingest.parsers import (
    ParseError,
    cell_text,
    parse_amount,
    parse_date,
    parse_period,
)
from reconmind.ingest.readers import RawTable
from reconmind.normalize import normalize_code, normalize_company_code, normalize_gl_account

logger = logging.getLogger(__name__)

REQUIRED_HEADERS = (
    "Company Code", "Account", "Document Number", "Document Type", "Posting Date",
    "Posting Period", "Assignment", "Text", "Currency", "Reason Code", "User Name",
)
MAX_ERRORS_KEPT = 50
CLEARED_CODE = "CLR"

STATUS_OPEN = "OPEN"
STATUS_CLEARED = "CLEARED"
STATUS_HELD = "HELD"
STATUS_OUT_OF_SCOPE = "OUT_OF_SCOPE"


@dataclass(frozen=True)
class ImportConfig:
    """Configuration needed to validate a file, loaded once per import.

    Attributes:
        scenarios: (company_code, gl_account) to the amount column name.
        roles: (company_code, document_type) to role.
        exponents: currency to decimal places.
        default_amount_column: Column used for rows outside the matrix.
        date_order: "dmy" or "mdy", used only for ambiguous slash dates.
    """

    scenarios: dict[tuple[str, str], str]
    roles: dict[tuple[str, str], str]
    exponents: dict[str, int]
    default_amount_column: str
    date_order: str


def load_import_config(conn: sqlite3.Connection) -> ImportConfig:
    """Read the import configuration from the database.

    Args:
        conn: An open connection with seeded configuration.

    Returns:
        The configuration.

    Raises:
        reconmind.db.repo.ConfigLookupError: If a required parameter is missing, for
            example because ``scripts/seed_config.py`` has not been run.
    """
    return ImportConfig(
        scenarios={
            (r["company_code"], r["gl_account"]): r["amount_column"]
            for r in repo.get_active_matrix(conn)
        },
        roles=repo.get_doctype_roles(conn),
        exponents=repo.get_currency_exponents(conn),
        default_amount_column=repo.get_param(conn, "default_amount_column"),
        date_order=repo.get_param(conn, "date_order"),
    )


@dataclass(frozen=True)
class ImportRow:
    """One validated transaction, ready to store.

    Attributes:
        row_no: Row number in the source file (the header is row 1).
        company_code: 4-character company code.
        gl_account: GL account.
        document_number: SAP document number as text.
        document_type: Upper-case SAP document type.
        role: Business role from the config, or None if the type is not configured.
        posting_date: Posting date.
        posting_period: Posting period (1 to 16).
        assignment: Trimmed, upper-case assignment (grouping key).
        text: Trimmed line text.
        currency: Upper-case currency of the matching amount.
        amount_column: Name of the file column the amount came from.
        amount: Signed amount with the currency's decimals.
        amount_minor: The amount as an integer number of minor units.
        currency_exponent: Decimal places of the currency.
        source_reason_code: Reason Code as in the file (trimmed, case kept).
        user_name: SAP user.
        effective_status: OPEN, CLEARED, HELD or OUT_OF_SCOPE.
        cleared_by: "SOURCE" when the file says CLR, otherwise None.
        raw: Every cell of the source row as text, for the audit copy.
    """

    row_no: int
    company_code: str
    gl_account: str
    document_number: str
    document_type: str
    role: str | None
    posting_date: date
    posting_period: int
    assignment: str
    text: str
    currency: str
    amount_column: str
    amount: Decimal
    amount_minor: int
    currency_exponent: int
    source_reason_code: str
    user_name: str
    effective_status: str
    cleared_by: str | None
    raw: dict[str, str] = field(default_factory=dict)


@dataclass
class ValidationResult:
    """Outcome of validating a whole file.

    Attributes:
        rows: Valid rows (meaningful only when there are no errors).
        errors: Error messages, at most ``MAX_ERRORS_KEPT``.
        total_errors: Number of problems found, including those not kept.
        rows_skipped: Blank rows and total rows that were ignored.
    """

    rows: list[ImportRow] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)
    total_errors: int = 0
    rows_skipped: int = 0

    @property
    def ok(self) -> bool:
        """True when the file has no errors."""
        return self.total_errors == 0

    def add_error(self, message: str) -> None:
        """Record a problem (the message list is capped, the counter is not)."""
        self.total_errors += 1
        if len(self.errors) < MAX_ERRORS_KEPT:
            self.errors.append(message)


def classify_status(in_scope: bool, reason_code: str) -> tuple[str, str | None]:
    """Apply the status rules to one row.

    Scope is checked first; then the Reason Code: blank means open, "CLR" (any case)
    means cleared in the source, anything else means held for validation.

    Args:
        in_scope: Whether the company and GL pair is in the matrix.
        reason_code: Reason Code text (any spacing and case).

    Returns:
        (effective_status, cleared_by).
    """
    if not in_scope:
        return STATUS_OUT_OF_SCOPE, None
    code = reason_code.strip().upper()
    if code == "":
        return STATUS_OPEN, None
    if code == CLEARED_CODE:
        return STATUS_CLEARED, "SOURCE"
    return STATUS_HELD, None


def validate_table(table: RawTable, config: ImportConfig) -> ValidationResult:
    """Validate every row of a raw table.

    Args:
        table: Raw rows from ``readers.read_table``.
        config: Import configuration.

    Returns:
        A result with valid rows, or errors with row numbers. Missing required columns
        stop validation early, because no row can be interpreted without them.
    """
    result = ValidationResult()
    header_map = {h.strip().lower(): h for h in table.headers}

    missing = [name for name in REQUIRED_HEADERS if name.lower() not in header_map]
    if config.default_amount_column.lower() not in header_map:
        missing.append(config.default_amount_column)
    for name in missing:
        result.add_error(f"Missing column: {name}")
    if missing:
        return result

    reported_columns: set[str] = set()
    for row_no, cells in table.rows:
        _validate_row(row_no, cells, header_map, config, result, reported_columns)
    logger.info(
        "Validated %d rows: %d valid, %d skipped, %d errors",
        len(table.rows), len(result.rows), result.rows_skipped, result.total_errors,
    )
    return result


def _validate_row(
    row_no: int,
    cells: dict[str, object],
    header_map: dict[str, str],
    config: ImportConfig,
    result: ValidationResult,
    reported_columns: set[str],
) -> None:
    """Validate one row and append it, or its errors, to ``result``."""

    def get(name: str) -> object:
        return cells.get(header_map[name.lower()], "")

    def text_of(name: str) -> str:
        return cell_text(get(name)).strip()

    if all(cell_text(v).strip() == "" for v in cells.values()):
        result.rows_skipped += 1
        return
    document_number = text_of("Document Number")
    document_type_raw = text_of("Document Type")
    if document_number == "" and document_type_raw == "":
        logger.debug("Row %d skipped as a total row", row_no)
        result.rows_skipped += 1
        return

    problems: list[str] = []

    def attempt(label: str, action):  # noqa: ANN001, ANN202  (small local helper)
        try:
            return action()
        except (ParseError, ValueError) as error:
            problems.append(f"Row {row_no}: {label}: {error}")
            return None

    company = attempt("Company Code", lambda: normalize_company_code(get("Company Code")))
    gl_account = attempt("Account", lambda: normalize_gl_account(get("Account")))
    document_type = attempt("Document Type", lambda: normalize_code(document_type_raw))
    if document_number == "":
        problems.append(f"Row {row_no}: Document Number: is empty")
    currency = attempt("Currency", lambda: normalize_code(get("Currency")))
    exponent = config.exponents.get(currency) if currency else None
    if currency and exponent is None:
        problems.append(f"Row {row_no}: Currency: {currency!r} is not configured")
    posting_date = attempt(
        "Posting Date", lambda: parse_date(get("Posting Date"), config.date_order)
    )
    period = attempt("Posting Period", lambda: parse_period(get("Posting Period")))

    in_scope = (company, gl_account) in config.scenarios
    amount_column = (
        config.scenarios[(company, gl_account)] if in_scope else config.default_amount_column
    )
    amount = None
    if amount_column.lower() not in header_map:
        if amount_column not in reported_columns:
            reported_columns.add(amount_column)
            result.add_error(f"Missing column: {amount_column} (needed by company {company})")
    elif exponent is not None:
        amount = attempt(amount_column, lambda: parse_amount(get(amount_column), exponent))

    if problems:
        for message in problems:
            result.add_error(message)
        return
    required = (company, gl_account, document_type, currency, exponent, posting_date, period, amount)
    if any(value is None for value in required):
        return  # a missing amount column was already reported once for the whole file

    reason = text_of("Reason Code")
    status, cleared_by = classify_status(in_scope, reason)
    assert exponent is not None and amount is not None  # narrowed above, for type checkers
    result.rows.append(
        ImportRow(
            row_no=row_no,
            company_code=company,
            gl_account=gl_account,
            document_number=document_number,
            document_type=document_type,
            role=config.roles.get((company, document_type)),
            posting_date=posting_date,
            posting_period=period,
            assignment=text_of("Assignment").upper(),
            text=text_of("Text"),
            currency=currency,
            amount_column=amount_column,
            amount=amount,
            amount_minor=int(amount.scaleb(exponent)),
            currency_exponent=exponent,
            source_reason_code=reason,
            user_name=text_of("User Name"),
            effective_status=status,
            cleared_by=cleared_by,
            raw={str(k): cell_text(v) for k, v in cells.items()},
        )
    )
