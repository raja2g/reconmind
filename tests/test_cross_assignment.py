"""Tests for reconmind.rules.cross_assignment: linking leases and invoices across assignments."""

from datetime import date

from reconmind.rules.cross_assignment import find_cross_assignment
from reconmind.rules.matcher import match_group
from reconmind.rules.model import Line

_ids = iter(range(1, 10**9))


def _lease_group(assignment, amount, company="1001", gl="26001000", currency="EUR", text="Lease"):
    line = Line(next(_ids), company, gl, assignment, f"L-{assignment}", "AB", "LEASING",
                date(2026, 4, 1), 4, text, currency, 2, -amount)
    return match_group(line.group_key, [line])


def _invoice_group(assignment, amount, text, company="1001", gl="26001000", currency="EUR"):
    line = Line(next(_ids), company, gl, assignment, f"I-{assignment}", "KR", "INVOICE",
                date(2026, 4, 18), 4, text, currency, 2, amount)
    return match_group(line.group_key, [line])


def test_a_text_link_with_an_exact_amount_is_matched():
    lease = _lease_group("BMW X3", 120000)
    invoice = _invoice_group("PO4500123/2026", 120000, "Invoice leasing April BMWX3")
    found = find_cross_assignment([lease, invoice])
    assert len(found.matches) == 1 and found.consumed == {lease.group_key, invoice.group_key}
    match = found.matches[0]
    assert match.match_type == "CROSS_ASSIGNMENT" and match.basis == "AMOUNT+TEXT"
    assert match.amount_minor == 120000


def test_one_invoice_covering_two_leases_matches_as_a_component():
    x2 = _lease_group("BMW X2", 40000)
    rover = _lease_group("LAND ROVER DISCOVE", 60000)
    invoice = _invoice_group("PO4500200/2026", 100000, "April BMWX2 Land Rover Discovery")
    found = find_cross_assignment([x2, rover, invoice])
    assert len(found.matches) == 1 and len(found.consumed) == 3
    assert len(found.matches[0].lease_units) == 2


def test_one_lease_covering_two_invoices_matches_as_a_component():
    lease = _lease_group("BMW X3", 100000)
    first = _invoice_group("PO1", 60000, "Part one BMW X3")
    second = _invoice_group("PO2", 40000, "Part two BMW-X3")
    found = find_cross_assignment([lease, first, second])
    assert len(found.matches) == 1 and len(found.matches[0].invoice_units) == 2


def test_a_text_link_without_matching_amounts_only_creates_candidates():
    lease = _lease_group("BMW X3", 120000)
    invoice = _invoice_group("PO1", 119000, "Invoice BMWX3")
    found = find_cross_assignment([lease, invoice])
    assert found.matches == [] and found.consumed == set()
    assert found.candidates[lease.group_key] == [{"group_key": invoice.group_key, "basis": "TEXT"}]
    assert found.candidates[invoice.group_key] == [{"group_key": lease.group_key, "basis": "TEXT"}]


def test_an_equal_amount_without_text_is_flagged_not_cleared():
    lease = _lease_group("VOLVO XC90", 75000)
    invoice = _invoice_group("PO4500456/2026", 75000, "Vehicle service invoice")
    found = find_cross_assignment([lease, invoice])
    assert found.matches == []
    assert found.uncorroborated == {lease.group_key, invoice.group_key}
    assert found.candidates[lease.group_key][0]["basis"] == "AMOUNT"


def test_without_the_corroboration_rule_a_unique_amount_pair_is_cleared():
    lease = _lease_group("VOLVO XC90", 75000)
    invoice = _invoice_group("PO4500456/2026", 75000, "Vehicle service invoice")
    found = find_cross_assignment([lease, invoice], require_text_corroboration=False)
    assert len(found.matches) == 1 and found.matches[0].basis == "AMOUNT"


def test_an_ambiguous_amount_is_never_guessed():
    leases = [_lease_group("CAR A", 75000), _lease_group("CAR B", 75000)]
    invoice = _invoice_group("PO1", 75000, "Vehicle service invoice")
    found = find_cross_assignment(leases + [invoice], require_text_corroboration=False)
    assert found.matches == [] and found.uncorroborated == set() and found.candidates == {}


def test_other_companies_gl_accounts_and_currencies_are_never_linked():
    lease = _lease_group("BMW X3", 120000)
    for other in (
        _invoice_group("PO1", 120000, "BMWX3", company="1002"),
        _invoice_group("PO2", 120000, "BMWX3", gl="26002000"),
        _invoice_group("PO3", 120000, "BMWX3", currency="USD"),
    ):
        found = find_cross_assignment([lease, other])
        assert found.matches == [] and found.candidates == {} and found.uncorroborated == set()


def test_a_component_larger_than_the_cap_is_not_cleared():
    leases = [_lease_group(f"CAR NUMBER {i}", 1000) for i in range(3)]
    invoice = _invoice_group("PO1", 3000, "CARNUMBER0 CARNUMBER1 CARNUMBER2")
    assert len(find_cross_assignment(leases + [invoice], max_units=3).matches) == 1
    assert find_cross_assignment(leases + [invoice], max_units=2).matches == []


def test_a_very_short_assignment_cannot_create_a_text_link():
    lease = _lease_group("A1", 50000)
    invoice = _invoice_group("PO1", 50000, "Invoice for A1")
    found = find_cross_assignment([lease, invoice])
    assert found.matches == [] and found.uncorroborated  # amount only, so flagged for a human


def test_groups_with_matches_or_both_sides_are_not_candidates():
    both = match_group("1001|26001000|X", [
        Line(next(_ids), "1001", "26001000", "X", "L", "AB", "LEASING", date(2026, 4, 1), 4,
             "t", "EUR", 2, -500),
        Line(next(_ids), "1001", "26001000", "X", "I", "KR", "INVOICE", date(2026, 4, 2), 4,
             "t", "EUR", 2, 400)])
    invoice = _invoice_group("PO1", 500, "Invoice X")
    assert find_cross_assignment([both, invoice]).candidates == {}
