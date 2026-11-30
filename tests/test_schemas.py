"""Tests for the Pydantic contract. These need the pydantic package (skipped without it)."""

import json
from decimal import Decimal
from pathlib import Path

import pytest

pytest.importorskip("pydantic")

from reconmind.ai.analysis import CatalogRules, check_payload  # noqa: E402
from reconmind.ai.analyze import AnalysisConfig, analyze_exception  # noqa: E402
from reconmind.ai.llm_client import MockLLM  # noqa: E402
from reconmind.ai.schemas import ExceptionAnalysis, analysis_json_schema, to_analysis  # noqa: E402
from reconmind.db.connection import connect, init_db  # noqa: E402
from reconmind.db.seed import seed_config  # noqa: E402
from reconmind.ingest.store import import_file  # noqa: E402
from reconmind.rules.reconcile import run_reconciliation  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
RULES = CatalogRules(frozenset(f"E{n:02d}" for n in range(1, 11)), frozenset({"E04", "E05", "E10"}))


def _valid(**override):
    payload = {
        "category_code": "E03", "confidence": 0.9, "rationale": "Lease 1000000012 has no invoice.",
        "evidence": [{"fact": "No invoice-side line", "supports": True}],
        "proposed_match_group_key": None, "cited_sources": [],
    }
    payload.update(override)
    return payload


def test_a_valid_payload_becomes_a_typed_object():
    analysis = to_analysis(_valid())
    assert isinstance(analysis, ExceptionAnalysis)
    assert analysis.category_code == "E03" and analysis.confidence == 0.9
    assert analysis.evidence[0].supports is True and analysis.proposed_match_group_key is None
    assert analysis.model_dump()["cited_sources"] == []


def test_the_contract_rejects_extra_fields_and_out_of_range_values():
    bad_payloads = [
        _valid(extra="x"), _valid(confidence=1.2), _valid(confidence=-0.1),
        _valid(rationale=" ".join(["w"] * 61)), _valid(rationale=" "), _valid(evidence=[]),
        _valid(evidence=[{"fact": "x", "supports": True, "more": 1}]),
        _valid(cited_sources=["a"] * 7), _valid(category_code="E"),
    ]
    for payload in bad_payloads:
        with pytest.raises(ValueError):
            to_analysis(payload)


def test_the_error_message_names_the_field():
    with pytest.raises(ValueError) as caught:
        to_analysis(_valid(confidence=5))
    assert "confidence" in str(caught.value)


def test_the_json_schema_describes_the_contract():
    schema = analysis_json_schema()
    assert set(schema["properties"]) == {
        "category_code", "confidence", "rationale", "evidence", "proposed_match_group_key",
        "cited_sources"}
    assert {"category_code", "confidence", "rationale", "evidence"} <= set(schema["required"])


def test_the_pure_checks_and_the_pydantic_model_agree_on_structure():
    cases = [
        _valid(), _valid(confidence=0), _valid(confidence=1), _valid(confidence=1.01),
        _valid(rationale=" ".join(["w"] * 60)), _valid(rationale=" ".join(["w"] * 61)),
        _valid(evidence=[{"fact": "x", "supports": False}] * 6),
        _valid(evidence=[{"fact": "x", "supports": False}] * 7), _valid(evidence=[]),
        _valid(cited_sources=["a"] * 6), _valid(cited_sources=["a"] * 7),
        _valid(proposed_match_group_key=None), _valid(unexpected=1),
    ]
    for payload in cases:
        pure_ok = check_payload(payload, RULES)[1] == []
        try:
            to_analysis(payload)
            pydantic_ok = True
        except ValueError:
            pydantic_ok = False
        # business-only rules (E01 key) are checked by the pure layer; none are used here
        assert pure_ok == pydantic_ok, payload


def test_the_full_service_returns_typed_analyses_with_the_default_converter():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    import_file(conn, ROOT / "data" / "samples" / "sample_01_transactions.csv")
    run_reconciliation(conn)
    config = AnalysisConfig("mock", "mock", "v1.0", 500, 2, 3, Decimal("4"))
    for (exception_id,) in conn.execute("SELECT id FROM exceptions").fetchall():
        outcome = analyze_exception(conn, MockLLM(), exception_id, config)
        assert outcome.status == "SUCCESS" and isinstance(outcome.analysis, ExceptionAnalysis)
        json.dumps(outcome.analysis.model_dump())  # serialisable for storage
