"""Turn what the matcher left over into exception specifications.

Purpose:
    Decide, for each group with leftovers, WHY it is an exception (the rule reason), what
    category the rules would suggest (E01 to E09), which hints apply, and which lines
    belong to it. The agent and the SME start from this specification.

Concepts used (good interview topics):
    * Rule-first, AI-second: this deterministic classification is the baseline. The
      agent may agree or disagree, but the rule reason and the numbers never change.
    * Evidence by arithmetic: the leasing net, invoice net and difference are computed in
      exact minor units, so the SME sees the true gap.
    * Stable signature: a hash of the line ids and the reason, so the same problem seen
      again is recognised and a changed problem is detected.

Finance example:
    Lease -480.00 against an invoice of +495.00: rule reason AMOUNT_DIFF, suggested E02
    (price deviation), difference +15.00.

Used by:
    ``reconmind.rules.reconcile``.
"""

from __future__ import annotations

import hashlib
import logging
from dataclasses import dataclass

from reconmind.rules.cross_assignment import CrossResult
from reconmind.rules.model import (
    PROBLEM_DOCTYPE_NOT_CONFIGURED,
    PROBLEM_MIXED_CURRENCY_DOCUMENT,
    ROLE_LEASING,
    GroupResult,
    Line,
    Unit,
)

logger = logging.getLogger(__name__)

REASON_NO_INVOICE_SIDE = "NO_INVOICE_SIDE"
REASON_NO_LEASING_SIDE = "NO_LEASING_SIDE"
REASON_AMOUNT_DIFF = "AMOUNT_DIFF"
REASON_REVERSAL_OPEN = "REVERSAL_OPEN"
REASON_EXACT_UNCORROBORATED = "EXACT_UNCORROBORATED"

HINT_INVOICE_AS_CREDIT = "INVOICE_AS_CREDIT"
HINT_CREDIT_AS_DEBIT = "CREDIT_AS_DEBIT"

MAX_CANDIDATES = 6  # the agent receives at most this many counterpart groups
_SIGNATURE_LENGTH = 32


@dataclass(frozen=True)
class ExceptionSpec:
    """Everything known about one exception before any AI looks at it.

    Attributes:
        group_key: Company, GL and assignment.
        company_code: Company code.
        gl_account: GL account.
        assignment: Assignment.
        rule_reason: Why the group is an exception.
        suggested_category: Rule-based category E01 to E09, or None.
        hints: Sign-error hints (INVOICE_AS_CREDIT, CREDIT_AS_DEBIT).
        flags: Informational flags from the matcher.
        lines: The lines that make up the exception.
        currency: Currency, or None if the lines mix currencies.
        currency_exponent: Decimal places of the currency, or None.
        leasing_net_minor: Sum of leasing lines, or None if currencies are mixed.
        invoice_net_minor: Sum of invoice-side lines, or None if currencies are mixed.
        candidates: Possible counterpart groups from the cross-assignment step.
    """

    group_key: str
    company_code: str
    gl_account: str
    assignment: str
    rule_reason: str
    suggested_category: str | None
    hints: tuple[str, ...]
    flags: tuple[str, ...]
    lines: tuple[Line, ...]
    currency: str | None
    currency_exponent: int | None
    leasing_net_minor: int | None
    invoice_net_minor: int | None
    candidates: tuple[dict[str, str], ...] = ()

    @property
    def diff_minor(self) -> int | None:
        """Leasing net plus invoice net (zero would mean a match)."""
        if self.leasing_net_minor is None or self.invoice_net_minor is None:
            return None
        return self.leasing_net_minor + self.invoice_net_minor

    @property
    def tx_ids(self) -> tuple[int, ...]:
        """Sorted ids of the transactions in the exception."""
        return tuple(sorted(line.tx_id for line in self.lines))

    @property
    def signature(self) -> str:
        """Hash of the line ids and the rule reason; changes when the problem changes."""
        text = ",".join(str(i) for i in self.tx_ids) + "|" + self.rule_reason
        return hashlib.sha256(text.encode()).hexdigest()[:_SIGNATURE_LENGTH]


def _lines_of(units: list[Unit]) -> list[Line]:
    """Flatten units into their lines."""
    return [line for unit in units for line in unit.lines]


def _spec(
    result: GroupResult,
    reason: str,
    suggested: str | None,
    lines: list[Line],
    hints: tuple[str, ...] = (),
    candidates: tuple[dict[str, str], ...] = (),
) -> ExceptionSpec:
    """Assemble a specification, computing nets only when one currency is involved."""
    currencies = {line.currency for line in lines}
    single = len(currencies) == 1
    leasing = sum(line.amount_minor for line in lines if line.role == ROLE_LEASING)
    invoice = sum(line.amount_minor for line in lines if line.role != ROLE_LEASING)
    return ExceptionSpec(
        group_key=result.group_key,
        company_code=result.company_code,
        gl_account=result.gl_account,
        assignment=result.assignment,
        rule_reason=reason,
        suggested_category=suggested,
        hints=hints,
        flags=tuple(result.flags),
        lines=tuple(sorted(lines, key=lambda line: line.tx_id)),
        currency=next(iter(currencies)) if single else None,
        currency_exponent=lines[0].currency_exponent if single else None,
        leasing_net_minor=leasing if single else None,
        invoice_net_minor=invoice if single else None,
        candidates=candidates[:MAX_CANDIDATES],
    )


def build_exception_spec(result: GroupResult, cross: CrossResult) -> ExceptionSpec | None:
    """Classify the leftovers of one group.

    Args:
        result: The matcher's result for the group.
        cross: The cross-assignment findings (candidate links and flags).

    Returns:
        An exception specification, or None if nothing is left to review (the group was
        fully matched, or was consumed by a cross-assignment match).
    """
    if result.group_key in cross.consumed:
        return None
    candidates = tuple(cross.candidates.get(result.group_key, ()))

    if result.problem == PROBLEM_DOCTYPE_NOT_CONFIGURED:
        return _spec(result, "DOCTYPE_NOT_CONFIGURED", None, result.all_lines)
    if result.problem == PROBLEM_MIXED_CURRENCY_DOCUMENT:
        return _spec(result, "MIXED_CURRENCY_DOCUMENT", None, result.all_lines)

    leftover_lease = _lines_of(result.residual_lease)
    leftover_invoice = _lines_of(result.residual_invoice)
    leftovers = leftover_lease + leftover_invoice

    if result.netting_issue:
        return _spec(result, result.netting_issue, "E02", leftovers)

    if not leftovers:
        if result.reversal_units and not result.has_lease_units:
            return _spec(result, REASON_REVERSAL_OPEN, "E09", _lines_of(result.reversal_units))
        return None

    hints: list[str] = []
    for unit in result.residual_invoice:
        if unit.role == "INVOICE" and unit.amount_minor < 0 and HINT_INVOICE_AS_CREDIT not in hints:
            hints.append(HINT_INVOICE_AS_CREDIT)
        if unit.role == "CREDIT" and unit.amount_minor > 0 and HINT_CREDIT_AS_DEBIT not in hints:
            hints.append(HINT_CREDIT_AS_DEBIT)

    if result.group_key in cross.uncorroborated:
        reason, suggested = REASON_EXACT_UNCORROBORATED, "E01"
    elif not result.residual_invoice:
        reason, suggested = REASON_NO_INVOICE_SIDE, "E03"
    elif not result.residual_lease:
        reason, suggested = REASON_NO_LEASING_SIDE, "E08"
    else:
        reason, suggested = REASON_AMOUNT_DIFF, "E02"
        if any(u.role == "ADJUSTMENT" for u in result.residual_invoice):
            suggested = "E09"
    if result.has_lease_units:  # sign errors only make sense when a lease exists
        if HINT_INVOICE_AS_CREDIT in hints:
            suggested = "E06"
        elif HINT_CREDIT_AS_DEBIT in hints:
            suggested = "E07"
    if candidates and not hints:
        suggested = "E01"
    return _spec(result, reason, suggested, leftovers, tuple(hints), candidates)
