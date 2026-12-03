"""Tests for reconmind.mcp_server.tools: the three tools and the invoke wrapper."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from reconmind.mcp_server.embeddings import EmbeddingError, TfidfEmbedder
from reconmind.mcp_server.rag import KnowledgeBase, build_index
from reconmind.mcp_server.tools import (
    TOOL_SPECS,
    ToolContext,
    ToolInputError,
    get_category_catalog,
    invoke,
    load_catalog,
    load_currencies,
    search_policy_kb,
    validate_netting,
)

ROOT = Path(__file__).resolve().parents[1]


def _context(tmp_path):
    index = tmp_path / "index.json"
    build_index(ROOT / "kb", TfidfEmbedder(), index)
    return ToolContext(KnowledgeBase.load(index), load_catalog(ROOT / "config" / "exception_catalog.yaml"),
                       load_currencies(ROOT / "config" / "currencies.yaml"))


def _line(doc, role, amount, currency="EUR", **extra):
    return {"doc_no": doc, "role": role, "amount": amount, "currency": currency, **extra}


def test_the_search_tool_finds_cited_passages_or_says_it_found_nothing(tmp_path):
    context = _context(tmp_path)
    hit = search_policy_kb(context, "How many documents can be netted together?", 3)
    assert hit["found"] and hit["results"][0]["citation"].endswith("netting-of-several-documents")
    miss = search_policy_kb(context, "How do I bake bread?")
    assert miss["found"] is False and miss["results"] == [] and "do not cover" in miss["message"]
    only = search_policy_kb(context, "no lease entry found", 4, "E08")
    assert only["results"] and all("E08" in r["categories"] for r in only["results"])


def test_the_search_tool_validates_its_arguments(tmp_path):
    context = _context(tmp_path)
    for kwargs in ({"query": ""}, {"query": "   "}, {"query": 5}, {"query": "x" * 501},
                   {"query": "ok", "top_k": 0}, {"query": "ok", "top_k": 9}, {"query": "ok", "top_k": True},
                   {"query": "ok", "top_k": "3"}, {"query": "ok", "category": "E11"},
                   {"query": "ok", "category": "e03"}, {"query": "ok", "category": 3}):
        with pytest.raises(ToolInputError):
            search_policy_kb(context, **kwargs)


def test_the_catalog_tool_returns_all_or_one_category(tmp_path):
    context = _context(tmp_path)
    everything = get_category_catalog(context)["categories"]
    assert [c["code"] for c in everything] == [f"E{n:02d}" for n in range(1, 11)]
    assert [c["code"] for c in everything if not c["detectable"]] == ["E04", "E05", "E10"]
    one = get_category_catalog(context, "E03")["categories"]
    assert len(one) == 1 and one[0]["name"] == "Invoice posting is missing" and one[0]["default_action"] == "WaitDocs"
    for bad in ("E11", "X1", 3):
        with pytest.raises(ToolInputError):
            get_category_catalog(context, bad)


def test_netting_one_lease_against_two_invoices(tmp_path):
    result = validate_netting(_context(tmp_path), [
        _line("L1", "LEASING", "-900.00"), _line("I1", "INVOICE", "500.00"), _line("I2", "INVOICE", "400.00")])
    assert result["valid"] and result["reasons"] == [] and result["total"] == "0.00"
    assert result["match_type"] == "1:N" and result["lease_documents"] == ["L1"]
    assert result["invoice_documents"] == ["I1", "I2"] and result["currency"] == "EUR"


def test_netting_other_shapes_and_roles(tmp_path):
    context = _context(tmp_path)
    one = validate_netting(context, [_line("L", "LEASING", -450), _line("I", "INVOICE", 450.0)])
    assert one["valid"] and one["match_type"] == "1:1"
    many = validate_netting(context, [_line("L1", "LEASING", "-300"), _line("L2", "LEASING", "-200"),
                                      _line("I1", "INVOICE", "350"), _line("I2", "GOODSRECEIPT", "150")])
    assert many["valid"] and many["match_type"] == "N:M"
    credit = validate_netting(context, [_line("L", "LEASING", "-100"), _line("I", "INVOICE", "150"),
                                        _line("C", "CREDIT", "-50")])
    assert credit["valid"]


def test_lines_of_one_document_are_added_up(tmp_path):
    result = validate_netting(_context(tmp_path), [
        _line("L", "LEASING", "-100.00"), _line("I", "INVOICE", "50.00"), _line("I", "INVOICE", "50.00")])
    assert result["valid"] and result["invoice_documents"] == ["I"] and result["match_type"] == "1:1"


def test_a_set_that_does_not_net_is_invalid_with_the_exact_difference(tmp_path):
    result = validate_netting(_context(tmp_path), [
        _line("L1", "LEASING", "-900.00"), _line("I1", "INVOICE", "500.00"), _line("I2", "INVOICE", "399.99")])
    assert result["valid"] is False and result["total"] == "-0.01"
    assert "-0.01" in result["reasons"][0]


def test_sets_missing_a_side_or_too_large_are_invalid(tmp_path):
    context = _context(tmp_path)
    assert "no leasing document" in validate_netting(context, [_line("I", "INVOICE", "10")])["reasons"][0]
    assert "no invoice-side" in validate_netting(context, [_line("L", "LEASING", "-10")])["reasons"][0]
    nine = [_line("L", "LEASING", "-900")] + [_line(f"I{i}", "INVOICE", "100") for i in range(9)]
    big = validate_netting(context, nine)
    assert big["valid"] is False and "9 invoice-side documents exceed the limit of 8" in big["reasons"]
    assert validate_netting(context, nine, max_per_side=9)["valid"]


def test_different_currencies_never_net(tmp_path):
    result = validate_netting(_context(tmp_path), [_line("L", "LEASING", "-10"), _line("I", "INVOICE", "10", "USD")])
    assert result["valid"] is False and result["total"] is None and "different currencies" in result["reasons"][0]


def test_yen_has_no_decimals(tmp_path):
    context = _context(tmp_path)
    near = validate_netting(context, [_line("L", "LEASING", "-80000", "JPY"), _line("I", "INVOICE", "80500", "JPY")])
    assert near["valid"] is False and near["total"] == "500"
    with pytest.raises(ToolInputError):
        validate_netting(context, [_line("L", "LEASING", "-100.5", "JPY"), _line("I", "INVOICE", "100", "JPY")])
    with pytest.raises(ToolInputError):
        validate_netting(context, [_line("L", "LEASING", "-1.005"), _line("I", "INVOICE", "1.00")])


def test_malformed_netting_input_is_rejected(tmp_path):
    context = _context(tmp_path)
    good = [_line("L", "LEASING", "-10"), _line("I", "INVOICE", "10")]
    bad_inputs = [
        ([], 8), ("lines", 8), ([5], 8), ([_line("", "LEASING", "-1")], 8), ([_line("L", "BOSS", "-1")], 8),
        ([_line("L", "LEASING", "abc")], 8), ([_line("L", "LEASING", True)], 8), ([_line("L", "LEASING", None)], 8),
        ([_line("L", "LEASING", "-1", "")], 8), ([_line("L", "LEASING", "-1", "XXX")], 8),
        ([_line("L", "LEASING", "-1", "XXX", exponent=7)], 8),
        ([_line("D", "LEASING", "-1"), _line("D", "INVOICE", "1")], 8),
        ([_line("D", "INVOICE", "1"), _line("D", "INVOICE", "1", "USD")], 8),
        ([_line(f"X{i}", "INVOICE", "1") for i in range(201)], 8), (good, 0), (good, 21), (good, True),
    ]
    for lines, limit in bad_inputs:
        with pytest.raises(ToolInputError):
            validate_netting(context, lines, limit)
    assert validate_netting(context, [_line("L", "LEASING", "-1", "XXX", exponent=2), _line("I", "INVOICE", "1", "XXX", exponent=2)])["valid"]


def test_invoke_returns_results_or_error_messages(tmp_path):
    context = _context(tmp_path)
    assert invoke(context, "get_category_catalog", {"code": "E01"})["categories"][0]["code"] == "E01"
    assert "Unknown tool" in invoke(context, "delete_everything")["error"]
    assert "Unexpected argument" in invoke(context, "search_policy_kb", {"query": "x", "bogus": 1})["error"]
    assert "Missing argument" in invoke(context, "validate_netting", {})["error"]
    assert "non-empty" in invoke(context, "search_policy_kb", {"query": ""})["error"]
    assert "E01 to E10" in invoke(context, "get_category_catalog", {"code": "Z9"})["error"]


def test_invoke_reports_an_unavailable_knowledge_base(tmp_path):
    class Broken:
        def search(self, *args, **kwargs):
            raise EmbeddingError("no key")

    broken = ToolContext(Broken(), [], {})
    assert "unavailable" in invoke(broken, "search_policy_kb", {"query": "x"})["error"] or "could not embed" in invoke(broken, "search_policy_kb", {"query": "x"})["error"]


def test_the_tool_specs_describe_themselves_for_a_model():
    assert [s.name for s in TOOL_SPECS] == ["search_policy_kb", "get_category_catalog", "validate_netting"]
    for spec in TOOL_SPECS:
        assert len(spec.description) > 60 and spec.input_schema["type"] == "object"
        assert set(spec.input_schema.get("required", [])) <= set(spec.input_schema["properties"])
        assert callable(spec.handler)
    assert "do not invent a rule" in TOOL_SPECS[0].description
