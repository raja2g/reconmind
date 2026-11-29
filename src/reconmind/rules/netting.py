"""Netting: several documents on each side that together add up to exactly zero.

Purpose:
    After 1:1 pairing, leftover leasing documents and leftover invoice-side documents may
    still offset each other as a set: one lease against two invoices (1:N), two leases
    against one invoice (N:1), or several against several (N:M). This module finds such a
    set, but only when the answer is unique and small enough to trust.

Concepts used (good interview topics):
    * Subset-sum search, bounded: with at most 8 documents per side there are at most
      255 non-empty subsets per side, so checking every combination is instant.
    * Why the bound matters: subset-sum explodes exponentially. A cap turns an impossible
      problem into a cheap one and moves the unusual cases to a human.
    * Refuse to guess: if two different sets would both net to zero (MULTI_SOLUTION) the
      engine cannot know which is right, so it raises an exception instead of picking.
    * "Documents" here are units: the lines of one document are already added together.

Finance example:
    Lease -900.00 against invoices +500.00 and +400.00 is one solution, so it is a 1:N
    match. Lease -200.00 against three invoices of +100.00 has three possible pairs of
    invoices, so it is MULTI_SOLUTION and a person decides.

Used by:
    ``reconmind.rules.matcher``.
"""

from __future__ import annotations

import logging
from collections import defaultdict

from reconmind.rules.matcher_support import period_index
from reconmind.rules.model import (
    FLAG_MULTI_DOC,
    ISSUE_MULTI_SOLUTION,
    ISSUE_TOO_LARGE,
    MATCH_MANY_TO_MANY,
    MATCH_MANY_TO_ONE,
    MATCH_ONE_TO_MANY,
    MATCH_ONE_TO_ONE,
    Match,
    Unit,
)

logger = logging.getLogger(__name__)


def match_type_for(lease_count: int, invoice_count: int) -> str:
    """Name the match type from the number of documents on each side.

    Args:
        lease_count: Number of leasing documents.
        invoice_count: Number of invoice-side documents.

    Returns:
        "1:1", "1:N", "N:1" or "N:M".
    """
    if lease_count == 1 and invoice_count == 1:
        return MATCH_ONE_TO_ONE
    if lease_count == 1:
        return MATCH_ONE_TO_MANY
    if invoice_count == 1:
        return MATCH_MANY_TO_ONE
    return MATCH_MANY_TO_MANY


def _subset_sums(units: list[Unit]) -> list[tuple[int, int]]:
    """List (sum, bitmask) for every non-empty subset of the units."""
    sums = []
    for mask in range(1, 1 << len(units)):
        total = sum(u.amount_minor for k, u in enumerate(units) if mask >> k & 1)
        sums.append((total, mask))
    return sums


def _pick(units: list[Unit], mask: int) -> tuple[Unit, ...]:
    """Return the units selected by a bitmask."""
    return tuple(u for k, u in enumerate(units) if mask >> k & 1)


def _build_match(group_key: str, lease: tuple[Unit, ...], invoice: tuple[Unit, ...]) -> Match:
    """Create a netting match from the chosen units."""
    indexes = [period_index(u.ym) for u in lease + invoice]
    return Match(
        group_key=group_key,
        match_type=match_type_for(len(lease), len(invoice)),
        lease_units=lease,
        invoice_units=invoice,
        amount_minor=abs(sum(u.amount_minor for u in lease)),
        currency=lease[0].currency,
        flags=(FLAG_MULTI_DOC,),
        period_spread=max(indexes) - min(indexes),
    )


def net_one_currency(
    group_key: str, lease: list[Unit], invoice: list[Unit], max_units: int
) -> tuple[Match | None, str | None, bool]:
    """Try to net the leftover documents of one currency.

    Args:
        group_key: Company, GL and assignment.
        lease: Leftover leasing units (one currency).
        invoice: Leftover invoice-side units (same currency).
        max_units: Largest number of documents allowed on one side.

    Returns:
        (match or None, issue or None, skipped). ``issue`` is MULTI_SOLUTION or TOO_LARGE
        when a decision is impossible; ``skipped`` is True when a side exceeds the cap but
        the totals do not net, so no search was attempted.
    """
    if not lease or not invoice:
        return None, None, False
    if len(lease) > max_units or len(invoice) > max_units:
        total = sum(u.amount_minor for u in lease) + sum(u.amount_minor for u in invoice)
        if total == 0:
            return None, ISSUE_TOO_LARGE, False
        return None, None, True

    invoice_by_sum: dict[int, list[int]] = defaultdict(list)
    for total, mask in _subset_sums(invoice):
        invoice_by_sum[total].append(mask)
    solutions: list[tuple[int, int]] = []
    for lease_total, lease_mask in _subset_sums(lease):
        for invoice_mask in invoice_by_sum.get(-lease_total, []):
            solutions.append((lease_mask, invoice_mask))
            if len(solutions) > 1:
                return None, ISSUE_MULTI_SOLUTION, False
    if not solutions:
        return None, None, False
    lease_mask, invoice_mask = solutions[0]
    return _build_match(group_key, _pick(lease, lease_mask), _pick(invoice, invoice_mask)), None, False


def net_units(
    group_key: str, lease: list[Unit], invoice: list[Unit], max_units: int
) -> tuple[list[Match], list[Unit], list[Unit], str | None, bool]:
    """Net leftover documents, one currency at a time.

    Args:
        group_key: Company, GL and assignment.
        lease: Leftover leasing units.
        invoice: Leftover invoice-side units.
        max_units: Largest number of documents allowed on one side.

    Returns:
        (matches, leasing units left, invoice units left, issue, skipped).
    """
    matches: list[Match] = []
    issue: str | None = None
    skipped = False
    used: set[int] = set()
    for currency in sorted({u.currency for u in lease} & {u.currency for u in invoice}):
        lease_c = [u for u in lease if u.currency == currency]
        invoice_c = [u for u in invoice if u.currency == currency]
        match, found_issue, was_skipped = net_one_currency(group_key, lease_c, invoice_c, max_units)
        skipped = skipped or was_skipped
        issue = issue or found_issue
        if match:
            matches.append(match)
            used.update(id(u) for u in match.lease_units + match.invoice_units)
    left_lease = [u for u in lease if id(u) not in used]
    left_invoice = [u for u in invoice if id(u) not in used]
    return matches, left_lease, left_invoice, issue, skipped
