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
    answer = dict(GOOD, cited_sources=["policy_x"])
    assert "CITATION_NOT_RETRIEVED" in evaluate(answer, {}, {"policy_y"}).flags
    assert "CITATION_NOT_RETRIEVED" not in evaluate(answer, {}, {"policy_x"}).flags
    assert "CITATION_NOT_RETRIEVED" not in evaluate(answer, {}, set()).flags


def test_bad_confidence_value_is_treated_as_zero():
    assert "LOW_CONFIDENCE" in evaluate(dict(GOOD, confidence="n/a"), {}).flags


def test_citation_matches_file_part_ignoring_section_and_case():
    answer = dict(GOOD, cited_sources=["Exception_Catalog.md#e03-invoice-posting-is-missing"])
    assert "CITATION_NOT_RETRIEVED" not in evaluate(answer, {}, {"exception_catalog.md"}).flags
    other = dict(GOOD, cited_sources=["secret_rules.md#x"])
    assert "CITATION_NOT_RETRIEVED" in evaluate(other, {}, {"exception_catalog.md"}).flags
