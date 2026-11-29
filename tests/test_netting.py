"""Tests for reconmind.rules.netting: unique, bounded subset netting."""

import random
from datetime import date
from itertools import combinations

from reconmind.rules.matcher import build_units
from reconmind.rules.model import Line
from reconmind.rules.netting import match_type_for, net_one_currency, net_units

_ids = iter(range(1, 10**9))


def _unit(doc, amount, role="INVOICE", currency="EUR", month=3):
    line = Line(next(_ids), "1001", "26001000", "A", doc, "AB" if role == "LEASING" else "KR",
                role, date(2026, month, 1), month, "t", currency, 2, amount)
    return build_units([line])[0]


def _leases(*amounts, currency="EUR"):
    return [_unit(f"L{i}", -a, "LEASING", currency) for i, a in enumerate(amounts)]


def _invoices(*amounts, currency="EUR"):
    return [_unit(f"I{i}", a, "INVOICE", currency) for i, a in enumerate(amounts)]


def test_match_types_follow_the_document_counts():
    assert match_type_for(1, 1) == "1:1"
    assert match_type_for(1, 2) == "1:N"
    assert match_type_for(3, 1) == "N:1"
    assert match_type_for(2, 2) == "N:M"


def test_one_lease_against_two_invoices():
    match, issue, skipped = net_one_currency("g", _leases(90000), _invoices(50000, 40000), 8)
    assert issue is None and not skipped
    assert match.match_type == "1:N" and match.amount_minor == 90000
    assert match.flags == ("MULTI_DOC",)


def test_two_leases_against_one_invoice():
    match, _, _ = net_one_currency("g", _leases(30000, 20000), _invoices(50000), 8)
    assert match.match_type == "N:1"


def test_many_to_many_when_the_whole_set_nets_to_zero():
    match, _, _ = net_one_currency("g", _leases(30000, 20000), _invoices(35000, 15000), 8)
    assert match.match_type == "N:M" and len(match.lease_units) == 2


def test_a_unique_subset_matches_and_leaves_the_rest():
    matches, left_lease, left_invoice, issue, _ = net_units(
        "g", _leases(90000, 5000), _invoices(50000, 40000), 8)
    assert issue is None and len(matches) == 1
    assert [u.amount_minor for u in left_lease] == [-5000] and left_invoice == []


def test_no_subset_means_no_match_and_no_issue():
    assert net_one_currency("g", _leases(48000), _invoices(49500), 8) == (None, None, False)
    assert net_one_currency("g", [], _invoices(100), 8) == (None, None, False)


def test_a_one_cent_difference_never_nets():
    assert net_one_currency("g", _leases(90000), _invoices(50000, 40001), 8)[0] is None


def test_two_possible_answers_are_refused():
    match, issue, _ = net_one_currency("g", _leases(20000), _invoices(10000, 10000, 10000), 8)
    assert match is None and issue == "MULTI_SOLUTION"


def test_more_documents_than_the_cap_that_net_are_too_large():
    match, issue, skipped = net_one_currency("g", _leases(90000), _invoices(*[10000] * 9), 8)
    assert match is None and issue == "TOO_LARGE" and not skipped


def test_more_documents_than_the_cap_that_do_not_net_are_skipped_quietly():
    match, issue, skipped = net_one_currency("g", _leases(95000), _invoices(*[10000] * 9), 8)
    assert (match, issue, skipped) == (None, None, True)


def test_exactly_the_cap_is_still_searched():
    match, issue, _ = net_one_currency("g", _leases(80000), _invoices(*[10000] * 8), 8)
    assert issue is None and match is not None and len(match.invoice_units) == 8


def test_currencies_are_netted_separately():
    lease = _leases(90000) + _leases(500, currency="USD")
    invoice = _invoices(50000, 40000) + _invoices(999, currency="USD")
    matches, left_lease, left_invoice, issue, _ = net_units("g", lease, invoice, 8)
    assert [m.currency for m in matches] == ["EUR"] and issue is None
    assert [u.currency for u in left_lease + left_invoice] == ["USD", "USD"]


def test_the_search_agrees_with_brute_force_on_random_sets():
    rng = random.Random(99)
    for _ in range(300):
        lease = _leases(*[rng.choice([100, 200, 300, 500, 700]) for _ in range(rng.randint(1, 4))])
        invoice = _invoices(*[rng.choice([100, 200, 300, 500, 700]) for _ in range(rng.randint(1, 4))])
        solutions = 0
        for a in range(1, len(lease) + 1):
            for sl in combinations(lease, a):
                for b in range(1, len(invoice) + 1):
                    for si in combinations(invoice, b):
                        if sum(u.amount_minor for u in sl) + sum(u.amount_minor for u in si) == 0:
                            solutions += 1
        match, issue, _ = net_one_currency("g", lease, invoice, 8)
        if solutions == 0:
            assert match is None and issue is None
        elif solutions == 1:
            assert match is not None and issue is None
            total = sum(u.amount_minor for u in match.lease_units + match.invoice_units)
            assert total == 0
        else:
            assert match is None and issue == "MULTI_SOLUTION"
