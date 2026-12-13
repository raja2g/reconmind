"""Day 12: the queries and helpers behind the screens, against the real schema (in-memory database)."""
import json
import tempfile
from pathlib import Path

import pytest

from reconmind.db.connection import connect, init_db
from reconmind.review import service
from reconmind.ui import data, pipeline

LEASE_KEY = "1001|26001000|VOLVO XC90"
INVOICE_KEY = "1001|26001000|PO4500456/2026"


@pytest.fixture
def db():
    conn = connect(":memory:")
    init_db(conn)
    conn.execute("PRAGMA foreign_keys = OFF")
    conn.execute("INSERT INTO reconciliation_runs (id) VALUES (1)")
    conn.commit()
    return conn


def add_tx(conn, doc, role, amount, assignment, status="OPEN", cleared_by=None, repeat=0):
    cur = conn.execute(
        "INSERT INTO transactions (batch_id, row_no, fingerprint, company_code, gl_account, document_number, "
        "document_type, role, posting_date, assignment, text, currency, amount_column, amount_minor, currency_exponent, "
        "effective_status, cleared_by, is_repeat, raw_json) VALUES (1, ?, ?, '1001', '26001000', ?, 'XX', ?, "
        "'2026-05-01', ?, 'some text', 'EUR', 'Amount in Local Currency', ?, 2, ?, ?, ?, '{}')",
        (int(doc[-3:]), "fp" + doc, doc, role, assignment, amount, status, cleared_by, repeat))
    conn.commit()
    return cur.lastrowid


def add_exc(conn, group_key, assignment, tx_ids, candidate=None, status="AWAITING_SME", category="E01", key=None,
            corr="c1", evidence=None, loop=0):
    cands = json.dumps([{"basis": "AMOUNT", "group_key": candidate}] if candidate else [])
    cur = conn.execute(
        "INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, rule_reason, "
        "suggested_category, currency_exponent, candidates_json, lines_sig, first_run_id, last_run_id, status, "
        "category_code, confidence, final_score, proposed_group_key, loop_count, evidence_json, rationale) "
        "VALUES (?, ?, '1001', '26001000', ?, 'EXACT_UNCORROBORATED', 'E01', 2, ?, 'sig', 1, 1, ?, ?, 0.9, 0.8, ?, ?, ?, 'because')",
        (corr, group_key, assignment, cands, status, category, key, loop, json.dumps(evidence) if evidence else None))
    exc_id = cur.lastrowid
    for tx in tx_ids:
        conn.execute("INSERT INTO exception_lines VALUES (?, ?)", (exc_id, tx))
    conn.commit()
    return exc_id


@pytest.fixture
def pair(db):
    lease = add_tx(db, "1000000017", "LEASING", -75000, "VOLVO XC90")
    invoice = add_tx(db, "5100000018", "INVOICE", 75000, "PO4500456/2026")
    evidence = {"flags": ["CITATION_NOT_RETRIEVED"], "netting": {INVOICE_KEY: {"valid": True, "total": "0.00"}},
                "evidence": [{"fact": "a", "supports": True}]}
    first = add_exc(db, LEASE_KEY, "VOLVO XC90", [lease], candidate=INVOICE_KEY, key=INVOICE_KEY, corr="c1",
                    evidence=evidence)
    second = add_exc(db, INVOICE_KEY, "PO4500456/2026", [invoice], candidate=LEASE_KEY, key=LEASE_KEY, corr="c2")
    return db, first, second


def test_money_formats_by_exponent():
    assert data.money(75000, 2) == "750.00"
    assert data.money(-5, 2) == "-0.05"
    assert data.money(1234, 0) == "1234"
    assert data.money(12345, 3) == "12.345"


def test_dashboard_counts(db):
    add_tx(db, "1000000001", "LEASING", -1, "A")
    add_tx(db, "1000000002", "LEASING", -1, "B", status="CLEARED", cleared_by="SME")
    add_tx(db, "1000000003", "LEASING", -1, "C", status="CLEARED", cleared_by="SOURCE")
    add_tx(db, "1000000004", "LEASING", -1, "D", status="HELD")
    add_tx(db, "1000000005", "LEASING", -1, "A", repeat=1)
    add_exc(db, "1001|26001000|A", "A", [], status="AWAITING_SME", category="E03")
    add_exc(db, "1001|26001000|B", "B", [], status="CLOSED_APPROVED", category="E03", corr="c2")
    result = data.dashboard(db)
    assert result["lines"] == {"OPEN": 1, "CLEARED": 2, "HELD": 1}
    assert result["repeats"] == 1 and result["cleared_by"] == {"SME": 1, "SOURCE": 1}
    assert result["exceptions_by_status"] == {"AWAITING_SME": 1, "CLOSED_APPROVED": 1}
    assert result["unresolved_by_category"] == {"E03": 1}


def test_queue_rows_show_flags_and_category(pair):
    db, first, _ = pair
    rows = data.queue_rows(db, "AWAITING_SME")
    row = [r for r in rows if r["id"] == first][0]
    assert row["flags"] == "CITATION_NOT_RETRIEVED" and row["category"] == "E01" and row["rounds"] == 0


def test_status_counts_and_spend(db):
    add_exc(db, "1001|26001000|A", "A", [], status="NEW", category=None)
    db.execute("INSERT INTO agent_runs (exception_id, llm_mode, cost_usd, outcome) VALUES (1, 'live', 0.002, 'SUCCESS')")
    db.execute("INSERT INTO agent_runs (exception_id, llm_mode, cost_usd, outcome) VALUES (1, 'mock', 0, 'SUCCESS')")
    db.commit()
    assert data.status_counts(db) == {"NEW": 1}
    assert data.live_spend(db) == {"usd": 0.002, "runs": 1}


def test_exception_detail_for_an_e01_pair_includes_the_preview(pair):
    db, first, second = pair
    detail = data.exception_detail(db, first)
    assert [line["amount"] for line in detail["lines"]] == ["-750.00"]
    assert [line["amount"] for line in detail["candidate_lines"]] == ["750.00"]
    assert detail["twin"] == {"id": second, "status": "AWAITING_SME"}
    assert detail["preview"]["ok"] is True and detail["preview"]["total"] == "750.00"
    assert len(detail["preview"]["lines"]) == 2
    assert "equal and opposite" in detail["reason_help"]


def test_exception_detail_explains_why_approval_would_clear_nothing(pair):
    db, first, _ = pair
    db.execute("UPDATE transactions SET amount_minor = 74000 WHERE document_number = '5100000018'")
    db.commit()
    preview = data.exception_detail(db, first)["preview"]
    assert preview["ok"] is False and "net to zero" in preview["reason"]


def test_no_preview_when_nothing_can_be_cleared(db):
    tx = add_tx(db, "1000000001", "LEASING", -1000, "A")
    exc = add_exc(db, "1001|26001000|A", "A", [tx], category="E03")
    assert data.exception_detail(db, exc)["preview"] is None
    assert data.exception_detail(db, 999) is None


def test_detail_lists_decisions_and_audit(pair):
    db, first, _ = pair
    service.request_info(db, first, "raja", "look again")
    detail = data.exception_detail(db, first)
    assert detail["decisions"][0]["decision"] == "REQUEST_INFO"
    assert [e["event_type"] for e in detail["audit"]] == ["EXCEPTION_INFO_REQUESTED"]


def test_held_lines_and_decisions(db):
    held = add_tx(db, "1000000001", "LEASING", -100, "A", status="HELD")
    add_tx(db, "1000000002", "LEASING", -100, "B")
    assert [h["id"] for h in data.held_lines(db)] == [held]
    service.held_decision(db, held, "RELEASE_OPEN", "raja", "ok")
    assert data.held_lines(db) == []
    history = data.line_history(db, held)
    assert history["status_history"][0]["to_status"] == "OPEN" and history["decisions"][0]["decision"] == "RELEASE_OPEN"


def test_audit_filters(pair):
    db, first, _ = pair
    service.request_info(db, first, "raja", "x")
    service.reject(db, first + 1, "raja", "no")
    assert set(data.event_types(db)) == {"EXCEPTION_INFO_REQUESTED", "EXCEPTION_REJECTED"}
    assert len(data.audit_events(db)) == 2
    assert len(data.audit_events(db, event_type="EXCEPTION_REJECTED")) == 1
    assert len(data.audit_events(db, correlation_id="c1")) == 1
    assert len(data.audit_events(db, limit=1)) == 1


def test_find_lines_by_document_number_or_id(pair):
    db, _, _ = pair
    assert [r["document_number"] for r in data.find_lines(db, "5100000018")] == ["5100000018"]
    assert len(data.find_lines(db, "1")) == 1
    assert data.find_lines(db, "") == [] and data.find_lines(db, "nope") == []


def test_upload_names_are_made_safe_and_files_are_saved():
    assert pipeline.safe_file_name("..\\..\\evil name?.csv") == "evil name_.csv"
    assert pipeline.safe_file_name("/etc/passwd") == "passwd"
    with tempfile.TemporaryDirectory() as folder:
        path = pipeline.save_upload("sample 01.csv", b"a,b\n1,2\n", Path(folder))
        assert path.read_bytes() == b"a,b\n1,2\n" and path.parent == Path(folder) / "data" / "uploads"
