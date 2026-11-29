"""Exact matching inside one group: reversal pairs, 1:1 pairing and netting.

Purpose:
    For each company, GL and assignment group: add up the lines of each document, set
    aside invoice-side documents that cancel each other, pair every leasing document with
    an invoice-side document of exactly the opposite amount, and net what remains.

Concepts used (good interview topics):
    * Deterministic algorithm: same input, same output; ties are broken by sorting.
    * Greedy best-first assignment: build every possible pair, score it, then take the
      best-scoring pairs first so each document is used at most once.
    * Exact integer arithmetic: ``lease + invoice == 0`` in minor units.
    * Informational flags instead of extra exceptions: a period gap or a text that names
      another month is noted but does not stop an exact match.
    * Netting (Day 6): what 1:1 pairing leaves over is netted by ``netting`` when the
      answer is unique. Cross-assignment matches and exceptions are separate modules.
    * The matcher only finds and reports; it changes nothing. Writing happens in
      ``reconmind.rules.reconcile``.

Finance example:
    Lease AB -450.00 posted in March and two invoices of +450.00 (March and April): the
    March invoice scores best (period gap 0), so it is paired and the April invoice is
    left over for a person to look at.

Used by:
    ``scripts/reconcile_preview.py`` and, from Day 6, the reconciliation service.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from reconmind.rules.model import (
    FLAG_MIXED_CURRENCY,
    FLAG_NETTING_SKIPPED,
    FLAG_PERIOD_GAP,
    FLAG_REVERSAL_PAIR,
    FLAG_TEXT_PERIOD_MISMATCH,
    FLAG_ZERO_UNIT,
    MATCH_ONE_TO_ONE,
    PROBLEM_DOCTYPE_NOT_CONFIGURED,
    PROBLEM_MIXED_CURRENCY_DOCUMENT,
    ROLE_LEASING,
    GroupResult,
    Line,
    Match,
    Unit,
)
from reconmind.rules.matcher_support import period_index, text_period
from reconmind.rules.netting import net_units
from reconmind.rules.scope import assert_same_scope, group_lines

logger = logging.getLogger(__name__)

_PERIOD_GAP_WEIGHT = 10  # one period of distance outweighs a text mismatch
_TEXT_MISMATCH_PENALTY = 1


def build_units(lines: list[Line]) -> list[Unit] | None:
    """Add up the lines of each document.

    Args:
        lines: Lines of one group (all must have a role).

    Returns:
        Units sorted by date and document number, or None if one document mixes
        currencies (such a group cannot be judged).
    """
    buckets: dict[tuple[str, int, str], list[Line]] = {}
    for line in lines:
        buckets.setdefault((line.document_number, line.year, line.document_type), []).append(line)
    units: list[Unit] = []
    for (number, year, doc_type), members in buckets.items():
        if len({m.currency for m in members}) > 1:
            return None
        members = sorted(members, key=lambda m: (m.posting_date, m.tx_id))
        first = members[0]
        units.append(
            Unit(
                document_number=number,
                document_type=doc_type,
                year=year,
                role=first.role or "",
                currency=first.currency,
                currency_exponent=first.currency_exponent,
                amount_minor=sum(m.amount_minor for m in members),
                ym=year * 100 + min(m.posting_period for m in members),
                text_ym=next((p for p in (text_period(m.text) for m in members) if p), 0),
                posting_date=first.posting_date,
                lines=tuple(members),
            )
        )
    return sorted(units, key=lambda u: u.sort_key)


def find_reversal_pairs(invoice_units: list[Unit]) -> tuple[list[Unit], list[Unit]]:
    """Set aside invoice-side documents that cancel each other.

    An invoice of +275.00 and a credit memo of -275.00 in the same currency net to zero
    without any leasing posting. They are removed before pairing, so they cannot be
    paired with a lease by accident.

    Args:
        invoice_units: Invoice-side units, sorted.

    Returns:
        (reversal units, remaining units).
    """
    used: set[int] = set()
    for i, first in enumerate(invoice_units):
        if i in used:
            continue
        for j in range(i + 1, len(invoice_units)):
            second = invoice_units[j]
            if (
                j not in used
                and first.currency == second.currency
                and first.amount_minor == -second.amount_minor
            ):
                used.update((i, j))
                break
    reversal = [u for k, u in enumerate(invoice_units) if k in used]
    rest = [u for k, u in enumerate(invoice_units) if k not in used]
    return reversal, rest


@dataclass(frozen=True)
class _Candidate:
    """A possible lease and invoice pair with its score (lower is better)."""

    score: int
    lease_index: int
    invoice_index: int
    lease: Unit
    invoice: Unit


def pair_one_to_one(
    lease_units: list[Unit], invoice_units: list[Unit]
) -> tuple[list[Match], list[Unit], list[Unit]]:
    """Pair each leasing unit with an invoice-side unit of exactly the opposite amount.

    Every possible pair (same currency, amounts add up to zero) is scored by the distance
    in posting periods (10 points per period) plus 1 point if the invoice text names a
    different month than the lease. The best-scoring pairs are taken first, and a unit is
    used at most once. Ties are broken by document number, so the result is deterministic.

    Args:
        lease_units: Leasing units, sorted.
        invoice_units: Invoice-side units, sorted (reversal pairs already removed).

    Returns:
        (matches, leasing units left over, invoice-side units left over).
    """
    candidates: list[_Candidate] = []
    for li, lease in enumerate(lease_units):
        for ii, invoice in enumerate(invoice_units):
            if lease.currency != invoice.currency or lease.amount_minor + invoice.amount_minor != 0:
                continue
            gap = abs(period_index(invoice.ym) - period_index(lease.ym))
            mismatch = invoice.text_ym not in (0, lease.ym)
            score = gap * _PERIOD_GAP_WEIGHT + (_TEXT_MISMATCH_PENALTY if mismatch else 0)
            candidates.append(_Candidate(score, li, ii, lease, invoice))
    candidates.sort(key=lambda c: (c.score, c.lease.sort_key, c.invoice.sort_key))

    used_lease: set[int] = set()
    used_invoice: set[int] = set()
    matches: list[Match] = []
    for cand in candidates:
        if cand.lease_index in used_lease or cand.invoice_index in used_invoice:
            continue
        used_lease.add(cand.lease_index)
        used_invoice.add(cand.invoice_index)
        gap = abs(period_index(cand.invoice.ym) - period_index(cand.lease.ym))
        flags: list[str] = []
        if gap > 0:
            flags.append(FLAG_PERIOD_GAP)
        if cand.invoice.text_ym not in (0, cand.lease.ym):
            flags.append(FLAG_TEXT_PERIOD_MISMATCH)
        matches.append(
            Match(
                group_key=_group_key_of(cand.lease),
                match_type=MATCH_ONE_TO_ONE,
                lease_units=(cand.lease,),
                invoice_units=(cand.invoice,),
                amount_minor=abs(cand.lease.amount_minor),
                currency=cand.lease.currency,
                flags=tuple(flags),
                period_spread=gap,
            )
        )
    left_lease = [u for k, u in enumerate(lease_units) if k not in used_lease]
    left_invoice = [u for k, u in enumerate(invoice_units) if k not in used_invoice]
    return matches, left_lease, left_invoice


def _group_key_of(unit: Unit) -> str:
    """Return the group key of a unit (all its lines share one)."""
    return unit.lines[0].group_key


def match_group(group_key: str, lines: list[Line], max_units: int = 8) -> GroupResult:
    """Find the exact matches inside one group.

    Order of work: check the scope, add up documents, set aside zero-sum documents, set
    aside invoice-side reversal pairs, pair leasing and invoice documents 1:1, then try to
    net what is left (one lease against several invoices and so on).

    Args:
        group_key: Company, GL and assignment of the group.
        lines: The group's open lines.
        max_units: Largest number of documents per side the netting search will try.

    Returns:
        The group result. If a document type has no configured role, or a document mixes
        currencies, ``problem`` is set and nothing is matched.

    Raises:
        reconmind.rules.model.ScopeViolation: If the lines are not from one company, GL
            account and assignment.
    """
    assert_same_scope(lines)
    first = lines[0]
    result = GroupResult(
        group_key=group_key,
        company_code=first.company_code,
        gl_account=first.gl_account,
        assignment=first.assignment,
        all_lines=list(lines),
    )
    if any(line.role is None for line in lines):
        result.problem = PROBLEM_DOCTYPE_NOT_CONFIGURED
        return result
    units = build_units(lines)
    if units is None:
        result.problem = PROBLEM_MIXED_CURRENCY_DOCUMENT
        return result

    result.zero_units = [u for u in units if u.amount_minor == 0]
    if result.zero_units:
        result.flags.append(FLAG_ZERO_UNIT)
    units = [u for u in units if u.amount_minor != 0]
    if len({u.currency for u in units}) > 1:
        result.flags.append(FLAG_MIXED_CURRENCY)

    lease = [u for u in units if u.role == ROLE_LEASING]
    invoice_side = [u for u in units if u.role != ROLE_LEASING]
    result.reversal_units, invoice_side = find_reversal_pairs(invoice_side)
    if result.reversal_units:
        result.flags.append(FLAG_REVERSAL_PAIR)

    result.has_lease_units = bool(lease)
    result.matches, left_lease, left_invoice = pair_one_to_one(lease, invoice_side)
    net_matches, left_lease, left_invoice, issue, skipped = net_units(
        group_key, left_lease, left_invoice, max_units
    )
    result.matches += net_matches
    result.residual_lease, result.residual_invoice = left_lease, left_invoice
    result.netting_issue = issue
    if skipped:
        result.flags.append(FLAG_NETTING_SKIPPED)
    return result


def match_all(lines: list[Line], max_units: int = 8) -> list[GroupResult]:
    """Run the matcher over every group.

    Args:
        lines: All eligible open lines (from ``scope.load_open_lines``).
        max_units: Largest number of documents per side the netting search will try.

    Returns:
        One result per group, in sorted group-key order.
    """
    results = [
        match_group(key, members, max_units) for key, members in group_lines(lines).items()
    ]
    matched = sum(len(r.matches) for r in results)
    logger.info("Matched %d pairs in %d groups (matcher only, nothing written)", matched, len(results))
    return results
