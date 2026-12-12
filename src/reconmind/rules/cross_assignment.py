"""Cross-assignment matching: leasing and invoices booked under different assignments.

Purpose:
    In some companies the lease is posted under a car name ("BMW X3") while the invoice
    carries a PO number ("PO4500123/2026") and names the car only in its text. Such
    postings never meet inside one assignment group. This module links them, strictly
    inside one company, one GL account and one currency.

Concepts used (good interview topics):
    * Graph components: groups are nodes, a text link (the lease assignment appears in the
      invoice text) is an edge, and each connected component is checked as a whole.
    * Corroboration guard (Blueprint D9): equal amounts alone can be a coincidence, so an
      amount-only match is NOT cleared automatically; it becomes an exception for the SME
      (EXACT_UNCORROBORATED). Text plus exact amount is trustworthy enough to clear.
    * Uniqueness: an amount-only link is only proposed when exactly one lease group and
      one invoice group share that amount.
    * Boundaries: partitions are keyed by (company, GL, currency), so nothing can match
      across companies, GL accounts or currencies.

Finance example:
    Leases BMW X2 (-400.00) and LAND ROVER DISCOVE (-600.00) and one PO invoice of
    +1,000.00 whose text names both cars form one component that nets to zero: cleared.
    A lease of -750.00 and an invoice of +750.00 with no shared text are only candidates.

Used by:
    ``reconmind.rules.reconcile``.
"""

from __future__ import annotations

import logging
from collections import defaultdict
from dataclasses import dataclass, field

from reconmind.rules.matcher_support import normalise, period_index, text_keys
from reconmind.rules.model import (
    FLAG_MULTI_DOC,
    MATCH_CROSS_ASSIGNMENT,
    GroupResult,
    Match,
    Unit,
)

logger = logging.getLogger(__name__)

BASIS_AMOUNT_TEXT = "AMOUNT+TEXT"
BASIS_AMOUNT = "AMOUNT"
BASIS_TEXT = "TEXT"
_GROUP_SEPARATOR = " + "


@dataclass
class CrossResult:
    """What the cross-assignment step found.

    Attributes:
        matches: Exact cross-assignment matches to clear automatically.
        consumed: Group keys whose leftovers are fully covered by a match.
        candidates: For each group, the other groups it might belong with, as
            ``{"group_key": ..., "basis": ...}`` dictionaries.
        uncorroborated: Groups with a unique equal-and-opposite partner but no text link.
    """

    matches: list[Match] = field(default_factory=list)
    consumed: set[str] = field(default_factory=set)
    candidates: dict[str, list[dict[str, str]]] = field(default_factory=dict)
    uncorroborated: set[str] = field(default_factory=set)


def _is_lease_only(result: GroupResult) -> bool:
    """True if the group's leftovers are leasing documents only."""
    return bool(
        result.residual_lease
        and not result.residual_invoice
        and not result.reversal_units
        and not result.matches
        and not result.problem
        and not result.netting_issue
        and len({u.currency for u in result.residual_lease}) == 1
    )


def _is_invoice_only(result: GroupResult) -> bool:
    """True if the group's leftovers are invoice-side documents only, with no lease at all."""
    return bool(
        result.residual_invoice
        and not result.residual_lease
        and not result.reversal_units
        and not result.matches
        and not result.has_lease_units
        and not result.problem
        and not result.netting_issue
        and len({u.currency for u in result.residual_invoice}) == 1
    )


def _units(result: GroupResult) -> list[Unit]:
    """Leftover units of a lease-only or invoice-only group."""
    return result.residual_lease or result.residual_invoice


def _net(result: GroupResult) -> int:
    """Total of the leftover units of a group in minor units."""
    return sum(u.amount_minor for u in _units(result))


def _group_text(result: GroupResult) -> str:
    """The searchable text of a group: its leftover line texts plus the group's own assignment.

    The assignment is included because an invoice may carry the contract number in its assignment
    field instead of its text. Everything is normalised (upper case, letters and digits only).
    """
    parts = [normalise(line.text) for u in _units(result) for line in u.lines]
    parts.append(normalise(result.assignment))
    return " ".join(parts)


def _add_candidate(found: CrossResult, group_key: str, other: str, basis: str) -> None:
    """Record that ``other`` may belong with ``group_key`` (no duplicates)."""
    entries = found.candidates.setdefault(group_key, [])
    if not any(e["group_key"] == other for e in entries):
        entries.append({"group_key": other, "basis": basis})


def _cross_match(leases: list[GroupResult], invoices: list[GroupResult], basis: str) -> Match:
    """Build one cross-assignment match from whole groups."""
    lease_units = tuple(u for r in leases for u in r.residual_lease)
    invoice_units = tuple(u for r in invoices for u in r.residual_invoice)
    indexes = [period_index(u.ym) for u in lease_units + invoice_units]
    keys = sorted(r.group_key for r in leases + invoices)
    return Match(
        group_key=_GROUP_SEPARATOR.join(keys),
        match_type=MATCH_CROSS_ASSIGNMENT,
        lease_units=lease_units,
        invoice_units=invoice_units,
        amount_minor=abs(sum(u.amount_minor for u in lease_units)),
        currency=lease_units[0].currency,
        flags=(FLAG_MULTI_DOC,),
        period_spread=max(indexes) - min(indexes),
        basis=basis,
    )


def _components(
    leases: list[GroupResult], invoices: list[GroupResult]
) -> list[tuple[list[GroupResult], list[GroupResult]]]:
    """Connect lease and invoice groups through text links; return linked components."""
    parent = {r.group_key: r.group_key for r in leases + invoices}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    texts = {r.group_key: _group_text(r) for r in invoices}
    linked: set[str] = set()
    for lease in leases:
        for invoice in invoices:
            if any(key in texts[invoice.group_key] for key in text_keys(lease.assignment)):
                parent[find(lease.group_key)] = find(invoice.group_key)
                linked.update((lease.group_key, invoice.group_key))
    buckets: dict[str, tuple[list[GroupResult], list[GroupResult]]] = {}
    for result in leases:
        if result.group_key in linked:
            buckets.setdefault(find(result.group_key), ([], []))[0].append(result)
    for result in invoices:
        if result.group_key in linked:
            buckets.setdefault(find(result.group_key), ([], []))[1].append(result)
    return [buckets[key] for key in sorted(buckets)]


def find_cross_assignment(
    results: list[GroupResult], max_units: int = 8, require_text_corroboration: bool = True
) -> CrossResult:
    """Link lease-only and invoice-only groups of the same company, GL and currency.

    Args:
        results: Group results from the matcher.
        max_units: Largest number of documents per side in one cross match.
        require_text_corroboration: If True (default), an equal amount without a text link
            is only flagged for the SME. If False, a unique amount-only pair is cleared.

    Returns:
        Matches to clear, candidate links, and groups flagged as uncorroborated.
    """
    found = CrossResult()
    partitions: dict[tuple[str, str, str], tuple[list[GroupResult], list[GroupResult]]] = (
        defaultdict(lambda: ([], []))
    )
    for result in results:
        if _is_lease_only(result):
            currency = result.residual_lease[0].currency
            partitions[(result.company_code, result.gl_account, currency)][0].append(result)
        elif _is_invoice_only(result):
            currency = result.residual_invoice[0].currency
            partitions[(result.company_code, result.gl_account, currency)][1].append(result)

    for key in sorted(partitions):
        leases, invoices = partitions[key]
        if not leases or not invoices:
            continue
        in_component: set[str] = set()
        for comp_leases, comp_invoices in _components(leases, invoices):
            in_component.update(r.group_key for r in comp_leases + comp_invoices)
            total = sum(_net(r) for r in comp_leases + comp_invoices)
            n_lease = sum(len(r.residual_lease) for r in comp_leases)
            n_invoice = sum(len(r.residual_invoice) for r in comp_invoices)
            if total == 0 and n_lease <= max_units and n_invoice <= max_units:
                found.matches.append(_cross_match(comp_leases, comp_invoices, BASIS_AMOUNT_TEXT))
                found.consumed.update(r.group_key for r in comp_leases + comp_invoices)
                continue
            for lease in comp_leases:
                for invoice in comp_invoices:
                    if any(k in _group_text(invoice) for k in text_keys(lease.assignment)):
                        _add_candidate(found, lease.group_key, invoice.group_key, BASIS_TEXT)
                        _add_candidate(found, invoice.group_key, lease.group_key, BASIS_TEXT)

        lone_leases: dict[int, list[GroupResult]] = defaultdict(list)
        lone_invoices: dict[int, list[GroupResult]] = defaultdict(list)
        for lease in leases:
            if lease.group_key not in in_component:
                lone_leases[_net(lease)].append(lease)
        for invoice in invoices:
            if invoice.group_key not in in_component:
                lone_invoices[-_net(invoice)].append(invoice)
        for amount in sorted(set(lone_leases) & set(lone_invoices)):
            if len(lone_leases[amount]) != 1 or len(lone_invoices[amount]) != 1:
                continue  # several candidates share the amount: do not guess
            lease, invoice = lone_leases[amount][0], lone_invoices[amount][0]
            if require_text_corroboration:
                found.uncorroborated.update((lease.group_key, invoice.group_key))
                _add_candidate(found, lease.group_key, invoice.group_key, BASIS_AMOUNT)
                _add_candidate(found, invoice.group_key, lease.group_key, BASIS_AMOUNT)
            else:
                found.matches.append(_cross_match([lease], [invoice], BASIS_AMOUNT))
                found.consumed.update((lease.group_key, invoice.group_key))
    logger.info(
        "Cross-assignment: %d matches, %d uncorroborated groups", len(found.matches),
        len(found.uncorroborated),
    )
    return found
