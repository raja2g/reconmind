"""Tests for reconmind.ai.analysis: JSON extraction and the business-rule checks."""

import json

from reconmind.ai.analysis import (
    CatalogRules,
    check_payload,
    extract_json,
    parse_payload,
)

CODES = frozenset(f"E{n:02d}" for n in range(1, 11))
RULES = CatalogRules(CODES, frozenset({"E04", "E05", "E10"}))


def _valid(**override):
    payload = {
        "category_code": "E03", "confidence": 0.9, "rationale": "Lease 1000000012 has no invoice.",
        "evidence": [{"fact": "No invoice-side line", "supports": True}],
        "proposed_match_group_key": None, "cited_sources": [],
    }
    payload.update(override)
    return payload


def _problems(**override):
    clean, problems = check_payload(_valid(**override), RULES)
    assert clean is None
    return " | ".join(problems)


def test_json_is_cut_out_of_stray_words_and_fences():
    assert extract_json('Sure! ```json\n{"a": 1}\n``` hope it helps') == '{"a": 1}'
    assert extract_json('{"a": {"b": 2}}') == '{"a": {"b": 2}}'
    assert extract_json("no object here") is None
    assert extract_json("} backwards {") is None
    assert extract_json("") is None


def test_a_valid_payload_passes_and_gets_default_cited_sources():
    payload = _valid()
    del payload["cited_sources"]
    clean, problems = check_payload(payload, RULES)
    assert problems == [] and clean["cited_sources"] == []
    assert check_payload(_valid(), RULES)[1] == []


def test_the_reply_must_be_an_object_with_exactly_the_known_fields():
    assert check_payload([1], RULES)[1] == ["reply must be a JSON object"]
    missing = _valid()
    del missing["rationale"]
    assert "missing field 'rationale'" in check_payload(missing, RULES)[1]
    assert "unexpected field 'secret'" in check_payload(_valid(secret=1), RULES)[1]


def test_the_category_must_be_in_the_catalog_or_undetermined():
    assert "not in the catalog" in _problems(category_code="E11")
    assert "not in the catalog" in _problems(category_code=3)
    assert "not in the catalog" in _problems(category_code="e03")
    assert check_payload(_valid(category_code="UNDETERMINED", confidence=0.3), RULES)[1] == []


def test_undetectable_categories_need_an_sme_instruction():
    for code in ("E04", "E05", "E10"):
        clean, problems = check_payload(_valid(category_code=code), RULES)
        assert clean is None and "SME instruction" in problems[0]
        clean, problems = check_payload(_valid(category_code=code), RULES, "It is for a closed contract")
        assert problems == []
    assert check_payload(_valid(category_code="E04"), RULES, "   ")[0] is None


def test_confidence_must_be_a_number_between_zero_and_one():
    for bad in (1.4, -0.1, "0.9", None, True):
        assert "confidence" in _problems(confidence=bad)
    for good in (0, 1, 0.55, 1.0):
        assert check_payload(_valid(confidence=good), RULES)[1] == []


def test_undetermined_needs_a_low_confidence():
    assert "UNDETERMINED" in _problems(category_code="UNDETERMINED", confidence=0.6)


def test_the_rationale_is_limited_to_sixty_words():
    assert check_payload(_valid(rationale=" ".join(["word"] * 60)), RULES)[1] == []
    assert "61 words" in _problems(rationale=" ".join(["word"] * 61))
    assert "rationale" in _problems(rationale="   ")
    assert "rationale" in _problems(rationale=5)


def test_evidence_needs_one_to_six_well_formed_items():
    assert "evidence must be a list" in _problems(evidence=[])
    assert "evidence must be a list" in _problems(evidence=[{"fact": "x", "supports": True}] * 7)
    assert "evidence item 1" in _problems(evidence=[{"fact": "x", "supports": "yes"}])
    assert "evidence item 1" in _problems(evidence=[{"fact": "", "supports": True}])
    assert "evidence item 1" in _problems(evidence=[{"fact": "x", "supports": True, "extra": 1}])
    assert "evidence item 1" in _problems(evidence=["a fact"])
    assert "evidence item 1" in _problems(evidence=[{"fact": "x" * 301, "supports": True}])


def test_a_counterpart_group_is_allowed_only_for_e01():
    assert check_payload(_valid(category_code="E01", proposed_match_group_key="1001|1|A"), RULES)[1] == []
    assert "only for category E01" in _problems(proposed_match_group_key="1001|1|A")
    assert "text or null" in _problems(category_code="E01", proposed_match_group_key="  ")


def test_cited_sources_must_be_a_short_list_of_texts():
    assert check_payload(_valid(cited_sources=["a.md#x"]), RULES)[1] == []
    assert "cited_sources" in _problems(cited_sources="a.md")
    assert "cited_sources" in _problems(cited_sources=[1])
    assert "cited_sources" in _problems(cited_sources=["a"] * 7)


def test_parse_payload_reports_each_kind_of_failure():
    assert parse_payload("nothing", RULES)[1] == ["no JSON object found in the reply"]
    assert "not valid JSON" in parse_payload("{bad json}", RULES)[1][0]
    clean, problems = parse_payload("Here: " + json.dumps(_valid()) + " thanks", RULES)
    assert problems == [] and clean["category_code"] == "E03"
    assert parse_payload(json.dumps(_valid(category_code="E99")), RULES)[0] is None
