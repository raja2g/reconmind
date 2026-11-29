"""Plain data objects used by the reconciliation rules.

Purpose:
    Give the rule engine small, immutable, easy-to-test objects instead of database
    rows: a ``Line`` (one stored transaction), a ``Unit`` (all lines of one document
    added together), a ``Match`` and a ``GroupResult``.

Concepts used (good interview topics):
    * Frozen dataclasses: once built, they cannot change, so a rule cannot silently
      alter the data it is judging.
    * Document units: an invoice often has a gross line and a VAT line. The business
      rule compares the whole document, so lines of one document are summed first.
    * Separation of data (this module) from logic (the matcher) from storage (scope).

Finance example:
    Invoice 5100000001 has two lines of 50.00 EUR. As a ``Unit`` it is one 100.00 EUR
    invoice that can match one 100.00 EUR lease posting.

Used by:
    ``reconmind.rules.scope`` and ``reconmind.rules.matcher``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date

logger = logging.getLogger(__name__)

ROLE_LEASING = "LEASING"
MATCH_ONE_TO_ONE = "1:1"
MATCH_ONE_TO_MANY = "1:N"
MATCH_MANY_TO_ONE = "N:1"
MATCH_MANY_TO_MANY = "N:M"
MATCH_CROSS_ASSIGNMENT = "CROSS_ASSIGNMENT"

ISSUE_MULTI_SOLUTION = "MULTI_SOLUTION"
ISSUE_TOO_LARGE = "TOO_LARGE"

PROBLEM_DOCTYPE_NOT_CONFIGURED = "DOCTYPE_NOT_CONFIGURED"
PROBLEM_MIXED_CURRENCY_DOCUMENT = "MIXED_CURRENCY_DOCUMENT"

FLAG_PERIOD_GAP = "PERIOD_GAP"
FLAG_TEXT_PERIOD_MISMATCH = "TEXT_PERIOD_MISMATCH"
FLAG_REVERSAL_PAIR = "REVERSAL_PAIR"
FLAG_MIXED_CURRENCY = "MIXED_CURRENCY"
FLAG_ZERO_UNIT = "ZERO_UNIT"
FLAG_MULTI_DOC = "MULTI_DOC"
FLAG_NETTING_SKIPPED = "NETTING_SKIPPED"


class ScopeViolation(ValueError):
    """Raised when lines from different companies, GL accounts or assignments are mixed."""


@dataclass(frozen=True)
class Line:
    """One open transaction, as the rules see it.

    Attributes:
        tx_id: Id of the stored transaction.
        company_code: Company code.
        gl_account: GL account.
        assignment: Trimmed, upper-case assignment.
        document_number: SAP document number.
        document_type: SAP document type.
        role: Business role (LEASING, INVOICE, ...) or None if not configured.
        posting_date: Posting date.
        posting_period: Posting period.
        text: Line text.
        currency: Currency of the amount.
        currency_exponent: Decimal places of the currency.
        amount_minor: Signed amount in minor units (negative for leasing postings).
    """

    tx_id: int
    company_code: str
    gl_account: str
    assignment: str
    document_number: str
    document_type: str
    role: str | None
    posting_date: date
    posting_period: int
    text: str
    currency: str
    currency_exponent: int
    amount_minor: int

    @property
    def group_key(self) -> str:
        """Company, GL and assignment joined with a pipe."""
        return f"{self.company_code}|{self.gl_account}|{self.assignment}"

    @property
    def year(self) -> int:
        """Posting year."""
        return self.posting_date.year


@dataclass(frozen=True)
class Unit:
    """All lines of one document added together.

    Attributes:
        document_number: SAP document number.
        document_type: SAP document type.
        year: Posting year (part of the document identity in SAP).
        role: Business role of the document.
        currency: Currency of the document.
        currency_exponent: Decimal places of the currency.
        amount_minor: Sum of the signed line amounts in minor units.
        ym: Year and period as one number, for example 202603.
        text_ym: Period named in the line text (for example "2026/03" gives 202603), or 0.
        posting_date: Earliest posting date of the lines.
        lines: The lines of the document, in a fixed order.
    """

    document_number: str
    document_type: str
    year: int
    role: str
    currency: str
    currency_exponent: int
    amount_minor: int
    ym: int
    text_ym: int
    posting_date: date
    lines: tuple[Line, ...]

    @property
    def sort_key(self) -> tuple[date, str, str]:
        """Stable ordering key: date, then document number, then type."""
        return (self.posting_date, self.document_number, self.document_type)


@dataclass(frozen=True)
class Match:
    """A set of units that net to exactly zero.

    Attributes:
        group_key: Company, GL and assignment of the group.
        match_type: "1:1", "1:N", "N:1", "N:M" or "CROSS_ASSIGNMENT".
        lease_units: Leasing units in the match.
        invoice_units: Invoice-side units in the match.
        amount_minor: Absolute amount of the leasing side in minor units.
        currency: Currency of the match.
        flags: Informational flags (PERIOD_GAP, TEXT_PERIOD_MISMATCH).
        period_spread: Periods between the two documents.
        basis: What linked the units ("ASSIGNMENT").
    """

    group_key: str
    match_type: str
    lease_units: tuple[Unit, ...]
    invoice_units: tuple[Unit, ...]
    amount_minor: int
    currency: str
    flags: tuple[str, ...] = ()
    period_spread: int = 0
    basis: str = "ASSIGNMENT"

    @property
    def documents(self) -> tuple[str, ...]:
        """Sorted document numbers of every unit in the match."""
        units = self.lease_units + self.invoice_units
        return tuple(sorted({u.document_number for u in units}))

    @property
    def tx_ids(self) -> tuple[int, ...]:
        """Ids of every transaction in the match."""
        units = self.lease_units + self.invoice_units
        return tuple(sorted(line.tx_id for u in units for line in u.lines))


@dataclass
class GroupResult:
    """What the matcher found in one company, GL and assignment group.

    Attributes:
        group_key: Company, GL and assignment.
        company_code: Company code.
        gl_account: GL account.
        assignment: Assignment.
        matches: Exact matches found.
        residual_lease: Leasing units left over.
        residual_invoice: Invoice-side units left over.
        reversal_units: Invoice-side units that cancel each other (invoice and credit).
        zero_units: Documents whose own lines add up to zero.
        flags: Group-level flags (REVERSAL_PAIR, MIXED_CURRENCY, ZERO_UNIT).
        problem: Set when the group cannot be judged at all (for example a document
            type with no configured role); then nothing was matched.
        netting_issue: MULTI_SOLUTION or TOO_LARGE when netting could not be decided.
        has_lease_units: True if the group contains any leasing document.
        all_lines: Every line of the group, for exception reporting.
    """

    group_key: str
    company_code: str
    gl_account: str
    assignment: str
    matches: list[Match] = field(default_factory=list)
    residual_lease: list[Unit] = field(default_factory=list)
    residual_invoice: list[Unit] = field(default_factory=list)
    reversal_units: list[Unit] = field(default_factory=list)
    zero_units: list[Unit] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    problem: str | None = None
    netting_issue: str | None = None
    has_lease_units: bool = False
    all_lines: list[Line] = field(default_factory=list)

    @property
    def has_leftovers(self) -> bool:
        """True when anything remains unmatched, including a reversal-only group."""
        return bool(
            self.problem
            or self.netting_issue
            or self.residual_lease
            or self.residual_invoice
            or self.reversal_units
        )
