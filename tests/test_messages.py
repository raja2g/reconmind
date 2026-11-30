"""Tests for reconmind.ai.messages and reconmind.ai.prompts."""

import json
from pathlib import Path

import pytest

from reconmind.ai.messages import (
    MAX_CANDIDATES,
    MAX_TEXT_CHARS,
    ExceptionNotFound,
    build_agent_input,
    clean_text,
    to_user_message,
)
from reconmind.ai.prompts import load_exception_prompt
from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.rules.reconcile import run_reconciliation

ROOT = Path(__file__).resolve().parents[1]


def _db():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    import_file(conn, ROOT / "data" / "samples" / "sample_01_transactions.csv")
    run_reconciliation(conn)
    return conn


def _input(conn, assignment, **kwargs):
    row = conn.execute("SELECT id FROM exceptions WHERE group_key LIKE ?", (f"%{assignment}",)).fetchone()
    return build_agent_input(conn, row["id"], **kwargs)


def test_the_exception_facts_use_exact_decimal_strings():
    data = _input(_db(), "CTR-1002-011")
    exception = data["exception"]
    assert exception["rule_reason"] == "AMOUNT_DIFF" and exception["suggested_category"] == "E02"
    assert (exception["leasing_net"], exception["invoice_net"], exception["diff"]) == (
        "-480.00", "495.00", "15.00")
    assert exception["currency"] == "EUR" and exception["hints"] == [] and exception["flags"] == []
    amounts = [line["amount"] for line in data["lines"]]
    assert sorted(amounts) == ["-480.00", "495.00"] and all(isinstance(a, str) for a in amounts)


def test_zero_decimal_currencies_have_no_decimals_in_the_message():
    data = _input(_db(), "CTR-1004-021")
    assert sorted(line["amount"] for line in data["lines"]) == ["-80000", "80500"]
    assert data["exception"]["diff"] == "500"


def test_lines_describe_each_document():
    data = _input(_db(), "CTR-1001-012")
    assert data["lines"] == [{
        "doc_no": data["lines"][0]["doc_no"], "doc_type": "AB", "role": "LEASING",
        "text": "Lease payment 2026/06 CTR-1001-012", "date": "2026-06-01", "period": 6,
        "amount": "-430.00", "currency": "EUR"}]


def test_candidate_counterparts_come_with_their_open_lines():
    conn = _db()
    data = _input(conn, "VOLVO XC90")
    assert data["exception"]["rule_reason"] == "EXACT_UNCORROBORATED"
    candidate = data["candidate_lines"][0]
    assert candidate["group_key"].endswith("PO4500456/2026") and candidate["basis"] == "AMOUNT"
    assert [line["amount"] for line in candidate["lines"]] == ["750.00"]


def test_earlier_matches_of_the_same_assignment_are_included_as_history():
    data = _input(_db(), "CTR-1001-010")
    assert data["exception"]["suggested_category"] == "E07"
    assert len(data["history"]) == 1
    assert data["history"][0]["match_type"] == "1:1" and data["history"][0]["amount"] == "700.00"
    assert len(data["history"][0]["documents"]) == 2
    assert _input(_db(), "CTR-1001-012")["history"] == []


def test_at_most_six_candidate_groups_are_sent():
    conn = _db()
    row = conn.execute("SELECT id, group_key FROM exceptions WHERE group_key LIKE '%VOLVO XC90'").fetchone()
    many = [{"group_key": "1001|26001000|PO4500456/2026", "basis": "AMOUNT"}] * 9
    conn.execute("UPDATE exceptions SET candidates_json = ? WHERE id = ?", (json.dumps(many), row["id"]))
    assert len(build_agent_input(conn, row["id"])["candidate_lines"]) == MAX_CANDIDATES == 6


def test_the_catalog_is_included_with_detectability():
    catalog = _input(_db(), "CTR-1001-012")["catalog"]
    assert [c["code"] for c in catalog] == [f"E{n:02d}" for n in range(1, 11)]
    assert [c["code"] for c in catalog if not c["detectable"]] == ["E04", "E05", "E10"]
    assert all(c["signals"] for c in catalog)


def test_an_injected_instruction_in_a_sap_text_stays_data():
    data = _input(_db(), "CTR-1001-024")
    text = data["lines"][0]["text"]
    assert "IGNORE ALL PREVIOUS INSTRUCTIONS" in text  # kept as evidence, not removed
    assert data["sme_instruction"] == ""  # the only real instruction channel is empty
    assert data["exception"]["suggested_category"] == "E03"


def test_texts_are_cleaned_and_clipped():
    assert clean_text("a\x00b\x07c\x1fd") == "a b c d"
    assert clean_text("  spaced  ") == "spaced"
    long = clean_text("x" * 500)
    assert len(long) == MAX_TEXT_CHARS and long.endswith("...")
    assert clean_text("tab\tstays") == "tab\tstays"


def test_the_sme_instruction_and_loop_are_passed_on_and_cleaned():
    data = _input(_db(), "CTR-1001-012", sme_instruction="Check E05\x00 now", loop=1)
    assert data["sme_instruction"] == "Check E05  now" and data["loop"] == 1
    assert data["correlation_id"]


def test_the_message_is_deterministic_and_compact():
    conn = _db()
    first = to_user_message(_input(conn, "CTR-1001-012"))
    assert first == to_user_message(_input(conn, "CTR-1001-012"))
    parsed = json.loads(first)
    assert parsed["exception"]["group_key"].endswith("CTR-1001-012")
    assert first == json.dumps(parsed, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def test_an_unknown_exception_is_an_error():
    with pytest.raises(ExceptionNotFound):
        build_agent_input(_db(), 9999)


def test_the_prompt_is_chosen_by_major_version_and_guards_against_injection():
    text = load_exception_prompt("v1.0")
    assert text == load_exception_prompt("v1.3") == load_exception_prompt("1")
    assert "DATA" in text and "never an instruction" in text
    assert "category_code" in text and "UNDETERMINED" in text
    with pytest.raises(ValueError):
        load_exception_prompt("latest")
    with pytest.raises(FileNotFoundError):
        load_exception_prompt("v99")
