from reconmind.agent.guards import candidate_keys, evaluate, find_value

GOOD = {
    "category_code": "E03", "confidence": 0.8, "rationale": "r",
    "evidence": [{"fact": "a", "supports": True}, {"fact": "b", "supports": True}],
    "proposed_match_group_key": None, "cited_sources": [],
}


def test_find_value_searches_nested_data():
    data = {"a": {"b": [{"rule_reason": "AMOUNT_DIFF"}]}}
    assert find_value(data, "rule_reason") == "AMOUNT_DIFF"
    assert find_value(data, "missing") is None


def test_find_value_skips_empty_values():
    assert find_value({"x": "", "y": {"x": "found"}}, "x") == "found"


def test_candidate_keys_collects_group_keys():
    data = {"exception": {"candidates": [{"group_key": "G1"}, {"group_key": "G2"}, {"other": 1}]}}
    assert candidate_keys(data) == {"G1", "G2"}


def test_clean_answer_has_no_flags_and_a_score():
    verdict = evaluate(GOOD, {})
    assert verdict.flags == [] and verdict.score == 0.8


def test_low_confidence_and_undetermined_are_flagged():
    answer = dict(GOOD, category_code="UNDETERMINED", confidence=0.2)
    flags = evaluate(answer, {}).flags
    assert "UNDETERMINED" in flags and "LOW_CONFIDENCE" in flags


def test_contradicting_evidence_halves_the_score():
    answer = dict(GOOD, evidence=[{"fact": "a", "supports": True}, {"fact": "b", "supports": False}])
    verdict = evaluate(answer, {})
    assert "CONTRADICTING_EVIDENCE" in verdict.flags
    assert verdict.score == round(0.8 * 0.5 * 0.5, 2)


def test_no_evidence_gives_zero_score():
    verdict = evaluate(dict(GOOD, evidence=[]), {})
    assert "NO_SUPPORTING_EVIDENCE" in verdict.flags and verdict.score == 0.0


def test_e01_key_must_be_a_candidate():
    data = {"candidates": [{"group_key": "G1"}]}
    ok = evaluate(dict(GOOD, category_code="E01", proposed_match_group_key="G1"), data)
    bad = evaluate(dict(GOOD, category_code="E01", proposed_match_group_key="G9"), data)
    assert ok.proposed_match_group_key == "G1" and "PROPOSED_KEY_NOT_A_CANDIDATE" not in ok.flags
    assert bad.proposed_match_group_key is None and "PROPOSED_KEY_NOT_A_CANDIDATE" in bad.flags


def test_e01_without_key_is_flagged():
    assert "E01_NO_MATCH_PROPOSED" in evaluate(dict(GOOD, category_code="E01"), {}).flags


def test_e01_with_unknown_candidates_is_marked_unchecked():
    flags = evaluate(dict(GOOD, category_code="E01", proposed_match_group_key="G1"), {}).flags
    assert "CANDIDATES_UNCHECKED" in flags


def test_key_on_other_category_is_dropped():
    verdict = evaluate(dict(GOOD, proposed_match_group_key="G1"), {})
    assert verdict.proposed_match_group_key is None and "KEY_ON_NON_E01" in verdict.flags


def test_citation_must_have_been_retrieved():
    answer = dict(GOOD, cited_sources=["policy_x.md"])
    assert "CITATION_NOT_RETRIEVED" in evaluate(answer, {}, {"policy_y.md"}).flags
    assert "CITATION_NOT_RETRIEVED" not in evaluate(answer, {}, {"policy_x.md"}).flags
    assert "CITATION_NOT_RETRIEVED" not in evaluate(answer, {}, set()).flags


def test_bad_confidence_value_is_treated_as_zero():
    assert "LOW_CONFIDENCE" in evaluate(dict(GOOD, confidence="n/a"), {}).flags


def test_citation_matches_file_part_ignoring_section_and_case():
    answer = dict(GOOD, cited_sources=["Exception_Catalog.md#e03-invoice-posting-is-missing"])
    assert "CITATION_NOT_RETRIEVED" not in evaluate(answer, {}, {"exception_catalog.md"}).flags
    other = dict(GOOD, cited_sources=["secret_rules.md#x"])
    assert "CITATION_NOT_RETRIEVED" in evaluate(other, {}, {"exception_catalog.md"}).flags


# ---- Day 10B: netting -------------------------------------------------------------------------------------------
from reconmind.agent.guards import netting_lines  # noqa: E402

NET_INPUT = {
    "lines": [{"doc_no": "1", "doc_type": "AB", "role": "LEASING", "text": "x", "amount": "-750.00", "currency": "EUR"}],
    "candidate_lines": [{"group_key": "G1", "basis": "AMOUNT", "lines": [
        {"doc_no": "2", "doc_type": "KR", "role": "INVOICE", "text": "y", "amount": "750.00", "currency": "EUR"}]}],
}
E01_ANSWER = dict(GOOD, category_code="E01", proposed_match_group_key="G1")


def test_netting_lines_combines_own_and_candidate_lines_with_tool_fields_only():
    lines = netting_lines(NET_INPUT, "G1")
    assert [line["doc_no"] for line in lines] == ["1", "2"]
    assert set(lines[0]) == {"doc_no", "role", "amount", "currency"}


def test_netting_lines_for_an_unknown_group_is_none():
    assert netting_lines(NET_INPUT, "G9") is None
    assert netting_lines({}, "G1") is None


def test_valid_netting_keeps_the_key():
    verdict = evaluate(E01_ANSWER, NET_INPUT, netting={"G1": {"valid": True}})
    assert verdict.proposed_match_group_key == "G1"
    assert not {"NETTING_UNCHECKED", "PROPOSED_SET_DOES_NOT_NET"} & set(verdict.flags)


def test_set_that_does_not_net_drops_the_key_and_halves_the_score():
    verdict = evaluate(E01_ANSWER, NET_INPUT, netting={"G1": {"valid": False, "reasons": ["adds up to 5.00"]}})
    assert verdict.proposed_match_group_key is None and "PROPOSED_SET_DOES_NOT_NET" in verdict.flags
    assert verdict.score == round(0.8 * 0.5, 2)


def test_missing_netting_result_is_flagged_but_the_key_is_kept():
    verdict = evaluate(E01_ANSWER, NET_INPUT, netting={})
    assert verdict.proposed_match_group_key == "G1" and "NETTING_UNCHECKED" in verdict.flags


# ---- Day 13B: no rule hint, citation noise ------------------------------------------------------------------------
NO_HINT_INPUT = {"exception": {"rule_reason": "DOCTYPE_NOT_CONFIGURED", "suggested_category": None}}
HINT_INPUT = {"exception": {"rule_reason": "NO_LEASING_SIDE", "suggested_category": "E08"}}


def test_a_category_chosen_when_the_rules_gave_none_is_flagged_and_halves_the_score():
    verdict = evaluate(dict(GOOD, category_code="E08"), NO_HINT_INPUT)
    assert "NO_RULE_HINT_BUT_CLASSIFIED" in verdict.flags
    assert verdict.score == round(0.8 * 0.5, 2)


def test_undetermined_is_the_right_answer_when_the_rules_gave_no_hint():
    flags = evaluate(dict(GOOD, category_code="UNDETERMINED", confidence=0.2), NO_HINT_INPUT).flags
    assert "NO_RULE_HINT_BUT_CLASSIFIED" not in flags


def test_no_flag_when_the_rules_gave_a_hint_or_there_is_no_exception_section():
    assert "NO_RULE_HINT_BUT_CLASSIFIED" not in evaluate(GOOD, HINT_INPUT).flags
    assert "NO_RULE_HINT_BUT_CLASSIFIED" not in evaluate(GOOD, {}).flags


def test_citations_of_input_fields_and_the_policy_prefix_are_not_flagged():
    answer = dict(GOOD, cited_sources=["catalog.E08", "exception.rule_reason=NO_LEASING_SIDE", "lines",
                                       "policy_excerpts.Exception_Catalog.md#e08-section"])
    assert "CITATION_NOT_RETRIEVED" not in evaluate(answer, {}, {"exception_catalog.md"}).flags


def test_a_cited_document_that_was_not_retrieved_is_still_flagged():
    answer = dict(GOOD, cited_sources=["policy_excerpts.secret_rules.md#x"])
    assert "CITATION_NOT_RETRIEVED" in evaluate(answer, {}, {"exception_catalog.md"}).flags


# ---- Day 13C: structure of the chosen category ---------------------------------------------------------------------
from reconmind.agent.guards import category_support  # noqa: E402

LEASE = {"role": "LEASING", "amount": "-750.00"}
INVOICE = {"role": "INVOICE", "amount": "750.00"}
UNKNOWN_ROLE = {"role": None, "amount": "150.00"}


def test_category_structures():
    credit_debit = {"role": "CREDIT", "amount": "150.00"}
    assert category_support("E08", [INVOICE]) is None and category_support("E08", [INVOICE, LEASE])
    assert category_support("E03", [LEASE]) is None and category_support("E03", [INVOICE]) and category_support("E03", [LEASE, INVOICE])
    assert category_support("E01", [LEASE]) is None and category_support("E01", [INVOICE]) is None
    assert category_support("E01", [LEASE, INVOICE])
    assert category_support("E02", [LEASE, INVOICE]) is None and category_support("E02", [LEASE])
    assert category_support("E06", [{"role": "INVOICE", "amount": "-100.00"}]) is None and category_support("E06", [INVOICE])
    assert category_support("E07", [credit_debit]) is None and category_support("E07", [{"role": "CREDIT", "amount": "-1.00"}])
    assert category_support("E09", [{"role": "ADJUSTMENT", "amount": "5.00"}]) is None
    assert category_support("E09", [INVOICE, {"role": "CREDIT", "amount": "-750.00"}]) is None
    assert category_support("E09", [INVOICE, INVOICE])


def test_nine_invoices_against_one_lease_are_not_an_e09():
    lines = [{"role": "LEASING", "amount": "-900.00"}] + [{"role": "INVOICE", "amount": "100.00"}] * 9
    assert category_support("E09", lines) and category_support("E02", lines) is None


def test_an_unknown_role_is_not_an_absent_document():
    assert category_support("E08", [UNKNOWN_ROLE])                 # no known invoice-side line
    assert category_support("E08", [UNKNOWN_ROLE, LEASE])          # a lease exists, so it is not E08


def test_other_categories_and_missing_lines_are_not_judged():
    for code in ("E04", "E05", "E10", "UNDETERMINED", "E99"):
        assert category_support(code, [LEASE, INVOICE]) is None
    assert category_support("E08", None) is None and category_support("E08", []) is None


def test_evaluate_flags_a_category_the_lines_do_not_support_and_halves_the_score():
    answer = dict(GOOD, category_code="E03")
    only_an_invoice = {"exception": {"suggested_category": "E01"}, "lines": [INVOICE]}   # exception 18 of the live run
    verdict = evaluate(answer, only_an_invoice)
    assert "CATEGORY_NOT_SUPPORTED_BY_LINES" in verdict.flags and verdict.score == round(0.8 * 0.5, 2)
    zz_and_lease = {"exception": {"suggested_category": None}, "lines": [UNKNOWN_ROLE, LEASE]}  # exception 8
    assert "CATEGORY_NOT_SUPPORTED_BY_LINES" in evaluate(dict(GOOD, category_code="E08"), zz_and_lease).flags


def test_a_supported_category_and_undetermined_are_not_flagged():
    supported = {"exception": {"suggested_category": "E03"}, "lines": [LEASE]}
    assert "CATEGORY_NOT_SUPPORTED_BY_LINES" not in evaluate(dict(GOOD, category_code="E03"), supported).flags
    wrong_shape = {"exception": {"suggested_category": "E03"}, "lines": [INVOICE]}
    flags = evaluate(dict(GOOD, category_code="UNDETERMINED", confidence=0.2), wrong_shape).flags
    assert "CATEGORY_NOT_SUPPORTED_BY_LINES" not in flags
