"""Tests for reconmind.rules.exceptions: rule reasons, suggestions, nets and signatures."""

from datetime import date

from reconmind.rules.cross_assignment import CrossResult
from reconmind.rules.exceptions import MAX_CANDIDATES, build_exception_spec
from reconmind.rules.matcher import match_group
from reconmind.rules.model import Line

_ids = iter(range(1, 10**9))


def _line(doc, doc_type, role, amount, currency="EUR", text="t"):
    return Line(next(_ids), "1001", "26001000", "A1", doc, doc_type, role, date(2026, 3, 1), 3,
                text, currency, 0 if currency == "JPY" else 2, amount)


def _lease(doc, amount):
    return _line(doc, "AB", "LEASING", -amount)


def _spec(*lines, cross=None, max_units=8):
    result = match_group(lines[0].group_key, list(lines), max_units)
    return build_exception_spec(result, cross or CrossResult())


def test_a_fully_matched_group_has_no_exception():
    assert _spec(_lease("1", 45000), _line("2", "KR", "INVOICE", 45000)) is None


def test_lease_without_invoice():
    spec = _spec(_lease("1", 43000))
    assert (spec.rule_reason, spec.suggested_category) == ("NO_INVOICE_SIDE", "E03")
    assert spec.leasing_net_minor == -43000 and spec.invoice_net_minor == 0
    assert spec.diff_minor == -43000


def test_invoice_without_lease():
    spec = _spec(_line("2", "KR", "INVOICE", 39000))
    assert (spec.rule_reason, spec.suggested_category) == ("NO_LEASING_SIDE", "E08")


def test_amount_difference_is_a_price_deviation():
    spec = _spec(_lease("1", 48000), _line("2", "KR", "INVOICE", 49500))
    assert (spec.rule_reason, spec.suggested_category, spec.diff_minor) == ("AMOUNT_DIFF", "E02", 1500)


def test_an_adjustment_suggests_the_ap_correction_category():
    spec = _spec(_lease("1", 80000), _line("2", "KR", "INVOICE", 90000),
                 _line("3", "SA", "ADJUSTMENT", 5000))
    assert (spec.rule_reason, spec.suggested_category) == ("AMOUNT_DIFF", "E09")


def test_an_invoice_posted_as_credit_is_a_sign_error_when_a_lease_exists():
    spec = _spec(_lease("1", 52000), _line("2", "KR", "INVOICE", -52000))
    assert (spec.rule_reason, spec.suggested_category) == ("AMOUNT_DIFF", "E06")
    assert spec.hints == ("INVOICE_AS_CREDIT",) and spec.diff_minor == -104000


def test_without_any_lease_a_negative_invoice_stays_missing_lease_not_a_sign_error():
    spec = _spec(_line("2", "KR", "INVOICE", -52000))
    assert (spec.rule_reason, spec.suggested_category) == ("NO_LEASING_SIDE", "E08")
    assert spec.hints == ("INVOICE_AS_CREDIT",)


def test_a_credit_memo_posted_as_debit_next_to_a_matched_pair_is_e07():
    spec = _spec(_lease("1", 70000), _line("2", "KR", "INVOICE", 70000),
                 _line("3", "KG", "CREDIT", 15000))
    assert (spec.rule_reason, spec.suggested_category) == ("NO_LEASING_SIDE", "E07")
    assert [line.document_number for line in spec.lines] == ["3"]  # only the leftover


def test_a_reversal_pair_without_lease_is_open_for_the_sme():
    spec = _spec(_line("1", "KR", "INVOICE", 27500), _line("2", "KA", "CREDIT", -27500))
    assert (spec.rule_reason, spec.suggested_category) == ("REVERSAL_OPEN", "E09")
    assert len(spec.lines) == 2 and spec.diff_minor == 0


def test_a_reversal_pair_next_to_a_matched_lease_raises_no_exception():
    assert _spec(_lease("1", 30000), _line("2", "KR", "INVOICE", 30000),
                 _line("3", "KR", "INVOICE", 27500), _line("4", "KA", "CREDIT", -27500)) is None


def test_netting_issues_become_exceptions():
    spec = _spec(_lease("1", 20000), *[_line(f"I{k}", "KR", "INVOICE", 10000) for k in range(3)])
    assert (spec.rule_reason, spec.suggested_category) == ("MULTI_SOLUTION", "E02")
    assert len(spec.lines) == 4
    big = _spec(_lease("1", 90000), *[_line(f"I{k}", "KR", "INVOICE", 10000) for k in range(9)])
    assert big.rule_reason == "TOO_LARGE" and big.diff_minor == 0


def test_unjudgeable_groups_report_their_problem_with_all_lines():
    spec = _spec(_lease("1", 15000), _line("2", "ZZ", None, 15000))
    assert (spec.rule_reason, spec.suggested_category) == ("DOCTYPE_NOT_CONFIGURED", None)
    mixed = _spec(_lease("1", 15000), _line("2", "KR", "INVOICE", 100),
                  _line("2", "KR", "INVOICE", 100, currency="USD"))
    assert mixed.rule_reason == "MIXED_CURRENCY_DOCUMENT" and mixed.currency is None
    assert mixed.leasing_net_minor is None and mixed.diff_minor is None


def test_zero_decimal_currency_is_carried():
    spec = _spec(_line("1", "AB", "LEASING", -80000, "JPY"), _line("2", "KR", "INVOICE", 80500, "JPY"))
    assert (spec.currency, spec.currency_exponent, spec.diff_minor) == ("JPY", 0, 500)


def test_cross_assignment_findings_change_the_suggestion_and_reason():
    lease = _lease("1", 75000)
    key = lease.group_key
    uncorroborated = _spec(lease, cross=CrossResult(uncorroborated={key}, candidates={
        key: [{"group_key": "other", "basis": "AMOUNT"}]}))
    assert (uncorroborated.rule_reason, uncorroborated.suggested_category) == (
        "EXACT_UNCORROBORATED", "E01")
    linked = _spec(_lease("1", 75000), cross=CrossResult(candidates={
        key: [{"group_key": "other", "basis": "TEXT"}]}))
    assert (linked.rule_reason, linked.suggested_category) == ("NO_INVOICE_SIDE", "E01")
    assert linked.candidates[0]["group_key"] == "other"


def test_a_consumed_group_has_no_exception():
    lease = _lease("1", 75000)
    assert _spec(lease, cross=CrossResult(consumed={lease.group_key})) is None


def test_candidates_are_capped_for_the_agent():
    lease = _lease("1", 75000)
    many = [{"group_key": f"g{i}", "basis": "TEXT"} for i in range(MAX_CANDIDATES + 4)]
    spec = _spec(lease, cross=CrossResult(candidates={lease.group_key: many}))
    assert len(spec.candidates) == MAX_CANDIDATES


def test_the_signature_is_stable_and_changes_with_the_lines():
    first = _spec(_lease("1", 43000))
    again = match_group(first.group_key, list(first.lines))
    same = build_exception_spec(again, CrossResult())
    assert same.signature == first.signature
    other = _spec(_lease("9", 43000))
    assert other.signature != first.signature
    assert len(first.signature) == 32
