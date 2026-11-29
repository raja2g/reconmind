"""Tests for reconmind.rules.matcher: units, reversal pairs, 1:1 pairing, scope and invariants."""

import random
from datetime import date

import pytest

from reconmind.rules.matcher import (
    build_units,
    find_reversal_pairs,
    match_all,
    match_group,
    pair_one_to_one,
    period_index,
    text_period,
)
from reconmind.rules.model import Line, ScopeViolation

_counter = iter(range(1, 10**9))


def _line(doc, doc_type="AB", role="LEASING", amount=-10000, month=3, text="t",
          company="1001", gl="26001000", assignment="A1", currency="EUR", exponent=2, day=1,
          year=2026):
    return Line(next(_counter), company, gl, assignment, doc, doc_type, role,
                date(year, month, day), month, text, currency, exponent, amount)


def _inv(doc, amount, month=3, **kw):
    return _line(doc, "KR", "INVOICE", amount, month, **kw)


def _group(*lines):
    return match_group(lines[0].group_key, list(lines))


def test_period_helpers():
    assert text_period("Lease 2026/03 x") == 202603
    assert text_period("Lease 2026-11") == 202611
    assert text_period("ref 202604") == 202604
    assert text_period("no month here 2026/13") == 0
    assert text_period("") == 0
    assert period_index(202603) - period_index(202512) == 3


def test_lines_of_one_document_are_added_up():
    lines = [_inv("100", 5000), _inv("100", 5000), _inv("101", 700)]
    units = build_units(lines)
    assert [(u.document_number, u.amount_minor, len(u.lines)) for u in units] == [
        ("100", 10000, 2), ("101", 700, 1)]


def test_a_document_mixing_currencies_cannot_be_judged():
    assert build_units([_inv("100", 5000), _inv("100", 5000, currency="USD")]) is None
    result = _group(_line("1"), _inv("100", 10000), _inv("100", 10000, currency="USD"))
    assert result.problem == "MIXED_CURRENCY_DOCUMENT" and result.matches == []


def test_an_exact_pair_is_matched_and_leaves_nothing():
    result = _group(_line("1", amount=-45000), _inv("100", 45000))
    assert len(result.matches) == 1 and not result.has_leftovers
    match = result.matches[0]
    assert match.match_type == "1:1" and match.amount_minor == 45000
    assert match.documents == ("1", "100") and match.flags == ()


def test_a_document_with_two_lines_matches_as_one_unit():
    result = _group(_line("1", amount=-10000), _inv("100", 5000), _inv("100", 5000))
    assert len(result.matches) == 1 and len(result.matches[0].invoice_units[0].lines) == 2
    assert len(result.matches[0].tx_ids) == 3


def test_a_one_cent_difference_is_not_a_match():
    result = _group(_line("1", amount=-45000), _inv("100", 45001))
    assert result.matches == [] and result.has_leftovers
    assert len(result.residual_lease) == 1 and len(result.residual_invoice) == 1


def test_the_same_sign_never_matches():
    result = _group(_line("1", amount=-45000), _inv("100", -45000))
    assert result.matches == []


def test_zero_decimal_currency_matches_exactly():
    result = _group(_line("1", amount=-1250000, currency="JPY", exponent=0),
                    _inv("100", 1250000, currency="JPY", exponent=0))
    assert len(result.matches) == 1 and result.matches[0].amount_minor == 1250000
    near = _group(_line("1", amount=-80000, currency="JPY", exponent=0),
                  _inv("100", 80500, currency="JPY", exponent=0))
    assert near.matches == []


def test_amounts_in_different_currencies_never_match():
    result = _group(_line("1", amount=-45000), _inv("100", 45000, currency="USD"))
    assert result.matches == [] and "MIXED_CURRENCY" in result.flags


def test_the_closest_period_wins_and_the_other_invoice_is_left_over():
    result = _group(_line("1", amount=-45000, month=3),
                    _inv("100", 45000, month=5), _inv("101", 45000, month=3))
    assert result.matches[0].documents == ("1", "101")
    assert [u.document_number for u in result.residual_invoice] == ["100"]


def test_a_period_gap_and_a_text_mismatch_are_flagged_but_still_match():
    result = _group(_line("1", amount=-45000, month=3, text="Lease 2026/03"),
                    _inv("100", 45000, month=4, text="Invoice 2026/04"))
    assert result.matches[0].flags == ("PERIOD_GAP", "TEXT_PERIOD_MISMATCH")
    assert result.matches[0].period_spread == 1


def test_a_text_naming_the_lease_month_is_preferred_when_periods_tie():
    result = _group(_line("1", amount=-45000, month=3, text="Lease 2026/03"),
                    _inv("100", 45000, month=3, text="Invoice 2026/04"),
                    _inv("101", 45000, month=3, text="Invoice 2026/03"))
    assert result.matches[0].documents == ("1", "101")


def test_ties_are_broken_deterministically_by_document_number():
    first = _group(_line("1", amount=-45000), _inv("200", 45000), _inv("100", 45000))
    second = _group(_line("1", amount=-45000), _inv("100", 45000), _inv("200", 45000))
    assert first.matches[0].documents == second.matches[0].documents == ("1", "100")


def test_an_invoice_and_its_credit_memo_are_set_aside_as_a_reversal_pair():
    result = _group(_inv("100", 27500), _line("200", "KA", "CREDIT", -27500))
    assert len(result.reversal_units) == 2 and result.matches == []
    assert "REVERSAL_PAIR" in result.flags and result.has_leftovers


def test_a_reversal_pair_cannot_be_paired_with_a_lease_by_accident():
    result = _group(_line("1", amount=-27500), _inv("100", 27500),
                    _line("200", "KA", "CREDIT", -27500))
    assert result.matches == [] and len(result.reversal_units) == 2
    assert [u.document_number for u in result.residual_lease] == ["1"]


def test_reversal_pairs_do_not_cross_currencies():
    reversal, rest = find_reversal_pairs(build_units(
        [_inv("100", 5000), _line("200", "KA", "CREDIT", -5000, currency="USD")]))
    assert reversal == [] and len(rest) == 2


def test_a_document_that_adds_up_to_zero_is_set_aside():
    result = _group(_inv("100", 5000), _inv("100", -5000), _line("1", amount=-300))
    assert [u.document_number for u in result.zero_units] == ["100"]
    assert "ZERO_UNIT" in result.flags and result.matches == []


def test_an_unconfigured_document_type_stops_matching_in_the_group():
    result = _group(_line("1", amount=-45000),
                    _line("100", "ZZ", None, 45000))
    assert result.problem == "DOCTYPE_NOT_CONFIGURED" and result.matches == []


def test_lines_from_two_companies_cannot_be_matched_together():
    with pytest.raises(ScopeViolation):
        match_group("x", [_line("1", amount=-45000), _inv("100", 45000, company="1002")])
    with pytest.raises(ScopeViolation):
        match_group("x", [_line("1", amount=-45000), _inv("100", 45000, gl="26002000")])


def test_equal_and_opposite_amounts_in_other_companies_or_gl_accounts_do_not_match():
    lines = [
        _line("1", amount=-45000, company="1001"),
        _inv("100", 45000, company="1002"),
        _inv("101", 45000, gl="26002000"),
        _inv("102", 45000, assignment="OTHER"),
    ]
    results = match_all(lines)
    assert len(results) == 4 and all(r.matches == [] for r in results)


def test_pairing_is_exact_even_for_large_amounts():
    big = 10**15 + 1  # an integer, exact where a float would not be
    result = _group(_line("1", amount=-big), _inv("100", big))
    assert len(result.matches) == 1


def test_random_groups_keep_the_matcher_invariants():
    rng = random.Random(1234)
    for case in range(300):
        lines = []
        expected_pairs = 0
        for k in range(rng.randint(1, 6)):
            amount = rng.randint(1, 500) * 100 + rng.choice([0, 0, 25])
            lines.append(_line(f"L{k}", amount=-amount, month=rng.randint(1, 12)))
            if rng.random() < 0.7:
                lines.append(_inv(f"I{k}", amount, month=rng.randint(1, 12)))
        for k in range(rng.randint(0, 3)):
            lines.append(_inv(f"N{k}", rng.randint(1, 900) * 100 + 7))  # noise
        rng.shuffle(lines)
        result = _group(*lines)
        used = []
        for match in result.matches:
            lease_total = sum(u.amount_minor for u in match.lease_units)
            invoice_total = sum(u.amount_minor for u in match.invoice_units)
            assert lease_total + invoice_total == 0  # every match nets to exactly zero
            used += [u.document_number for u in match.lease_units + match.invoice_units]
        left = [u.document_number for u in result.residual_lease + result.residual_invoice
                + result.reversal_units + result.zero_units]
        assert len(used) == len(set(used))  # no document is used twice
        all_docs = sorted({line.document_number for line in lines})
        assert sorted(used + left) == all_docs  # nothing lost, nothing invented
        # every leftover lease has no unused invoice of the opposite amount
        for lease in result.residual_lease:
            assert not any(i.amount_minor == -lease.amount_minor for i in result.residual_invoice)


def test_pair_one_to_one_on_empty_input():
    assert pair_one_to_one([], []) == ([], [], [])
