"""Day 11: saving the agent's result and the SME's decisions, against the real schema (in-memory database)."""
import json

import pytest

from reconmind.db.connection import connect, init_db
from reconmind.review import service
from reconmind.review.identity import reviewer_identity
from reconmind.review.service import DecisionError, StaleApproval

LEASE_KEY = "1001|26001000|VOLVO XC90"
INVOICE_KEY = "1001|26001000|PO4500456/2026"


@pytest.fixture
def db():
    conn = connect(":memory:")
    init_db(conn)
    conn.execute("PRAGMA foreign_keys = OFF")  # the tests insert only the rows they need
    conn.execute("INSERT INTO reconciliation_runs (id) VALUES (1)")
    conn.commit()
    return conn


def add_tx(conn, doc, role, amount, assignment, status="OPEN", currency="EUR", repeat=0):
    cur = conn.execute(
        "INSERT INTO transactions (batch_id, row_no, fingerprint, company_code, gl_account, document_number, "
        "document_type, role, posting_date, assignment, currency, amount_column, amount_minor, currency_exponent, "
        "effective_status, is_repeat, raw_json) VALUES (1, ?, ?, '1001', '26001000', ?, 'XX', ?, '2026-05-01', ?, ?, "
        "'Amount in Local Currency', ?, 2, ?, ?, '{}')",
        (int(doc[-3:]), "fp" + doc, doc, role, assignment, currency, amount, status, repeat))
    conn.commit()
    return cur.lastrowid


def add_exc(conn, group_key, assignment, tx_ids, candidate=None, status="AWAITING_SME", category="E01", key=None,
            corr="c1", previous=None, sig="sig1", loop=0):
    cands = json.dumps([{"basis": "AMOUNT", "group_key": candidate}] if candidate else [])
    cur = conn.execute(
        "INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, rule_reason, "
        "suggested_category, candidates_json, lines_sig, previous_exception_id, first_run_id, last_run_id, status, "
        "category_code, confidence, proposed_group_key, loop_count) "
        "VALUES (?, ?, '1001', '26001000', ?, 'EXACT_UNCORROBORATED', 'E01', ?, ?, ?, 1, 1, ?, ?, 0.9, ?, ?)",
        (corr, group_key, assignment, cands, sig, previous, status, category, key, loop))
    exc_id = cur.lastrowid
    for tx in tx_ids:
        conn.execute("INSERT INTO exception_lines VALUES (?, ?)", (exc_id, tx))
    conn.commit()
    return exc_id


@pytest.fixture
def pair(db):
    """Exceptions 1 and 2 are the same pair seen from both sides (like exceptions 9 and 8 in the sample data)."""
    lease = add_tx(db, "1000000017", "LEASING", -75000, "VOLVO XC90")
    invoice = add_tx(db, "5100000018", "INVOICE", 75000, "PO4500456/2026")
    first = add_exc(db, LEASE_KEY, "VOLVO XC90", [lease], candidate=INVOICE_KEY, key=INVOICE_KEY, corr="c1")
    second = add_exc(db, INVOICE_KEY, "PO4500456/2026", [invoice], candidate=LEASE_KEY, key=LEASE_KEY, corr="c2")
    return db, first, second, lease, invoice


def one(conn, sql, *args):
    return conn.execute(sql, args).fetchone()


# ---------------------------------------------------------------- approve
def test_approving_e01_clears_both_sides_as_sme_and_resolves_the_twin(pair):
    db, first, second, lease, invoice = pair
    result = service.approve(db, first, "raja", "looks right", "os_login")
    assert sorted(result.cleared_transaction_ids) == sorted([lease, invoice])
    for tx in (lease, invoice):
        row = one(db, "SELECT * FROM transactions WHERE id = ?", tx)
        assert row["effective_status"] == "CLEARED" and row["cleared_by"] == "SME"
        assert row["match_group_id"] == result.match_group_id
    group = one(db, "SELECT * FROM match_groups WHERE id = ?", result.match_group_id)
    assert group["auto_cleared"] == 0 and group["match_type"] == "CROSS_ASSIGNMENT" and group["basis"] == "SME_APPROVED"
    assert group["total_minor"] == 75000 and group["group_key"] == " + ".join(sorted([LEASE_KEY, INVOICE_KEY]))
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", first)["status"] == "CLOSED_APPROVED"
    twin = one(db, "SELECT status, close_reason FROM exceptions WHERE id = ?", second)
    assert twin["status"] == "RESOLVED_BY_MATCH" and str(first) in twin["close_reason"]
    assert result.resolved_exception_ids == [second]


def test_approval_leaves_an_audit_trail_and_a_decision_row(pair):
    db, first, _, lease, _ = pair
    service.approve(db, first, "raja", "ok", "typed")
    assert one(db, "SELECT decision, responder FROM approvals WHERE subject_id = ?", first)["decision"] == "APPROVE"
    event = one(db, "SELECT * FROM audit_events WHERE event_type = 'EXCEPTION_APPROVED'")
    assert event["actor_type"] == "SME" and event["actor"] == "raja"
    assert json.loads(event["details_json"])["name_source"] == "typed"
    history = db.execute("SELECT * FROM status_history WHERE transaction_id = ?", (lease,)).fetchall()
    assert [(h["from_status"], h["to_status"], h["actor"]) for h in history] == [("OPEN", "CLEARED", "raja")]


def test_approving_a_non_e01_category_closes_it_and_leaves_lines_open(db):
    tx = add_tx(db, "1000000001", "LEASING", -1000, "A BMW")
    exc = add_exc(db, "1001|26001000|A BMW", "A BMW", [tx], category="E03")
    result = service.approve(db, exc, "raja")
    assert result.cleared_transaction_ids == []
    assert one(db, "SELECT effective_status FROM transactions WHERE id = ?", tx)[0] == "OPEN"
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", exc)[0] == "CLOSED_APPROVED"


def test_e01_without_a_valid_key_is_approved_without_clearing(pair):
    db, first, _, lease, invoice = pair
    db.execute("UPDATE exceptions SET proposed_group_key = NULL WHERE id = ?", (first,))
    db.commit()
    result = service.approve(db, first, "raja")
    assert result.cleared_transaction_ids == []
    assert one(db, "SELECT COUNT(*) FROM transactions WHERE effective_status = 'CLEARED'")[0] == 0


@pytest.mark.parametrize("change", [
    "UPDATE transactions SET amount_minor = 74000 WHERE document_number = '5100000018'",      # no longer nets
    "UPDATE transactions SET effective_status = 'CLEARED' WHERE document_number = '5100000018'",  # already cleared
    "UPDATE transactions SET currency = 'USD' WHERE document_number = '5100000018'",          # currency changed
])
def test_stale_approval_clears_nothing_and_sends_the_exception_back(pair, change):
    db, first, _, _, _ = pair
    db.execute(change)
    db.commit()
    with pytest.raises(StaleApproval):
        service.approve(db, first, "raja")
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", first)[0] == "NEW"
    assert one(db, "SELECT COUNT(*) FROM match_groups")[0] == 0
    assert one(db, "SELECT COUNT(*) FROM transactions WHERE cleared_by = 'SME'")[0] == 0
    assert one(db, "SELECT COUNT(*) FROM audit_events WHERE event_type = 'APPROVAL_REFUSED_STALE'")[0] == 1
    assert one(db, "SELECT COUNT(*) FROM approvals")[0] == 0


def test_a_key_that_is_not_a_candidate_cannot_clear(pair):
    db, first, _, _, _ = pair
    db.execute("UPDATE exceptions SET proposed_group_key = '1001|26001000|SOMETHING ELSE' WHERE id = ?", (first,))
    db.commit()
    with pytest.raises(StaleApproval, match="candidate"):
        service.approve(db, first, "raja")


def test_a_second_open_line_on_the_candidate_side_must_also_net(pair):
    db, first, _, _, _ = pair
    add_tx(db, "5100000099", "INVOICE", 500, "PO4500456/2026")  # extra open line in the candidate group
    with pytest.raises(StaleApproval, match="net to zero"):
        service.approve(db, first, "raja")


def test_only_awaiting_sme_can_be_decided(pair):
    db, first, _, _, _ = pair
    db.execute("UPDATE exceptions SET status = 'NEW' WHERE id = ?", (first,))
    db.commit()
    for action in (service.approve, service.reject):
        with pytest.raises(DecisionError, match="NEW"):
            action(db, first, "raja")


def test_an_exception_with_a_newer_revision_cannot_be_approved(pair):
    db, first, _, _, _ = pair
    add_exc(db, LEASE_KEY, "VOLVO XC90", [], status="NEW", corr="c9", previous=first, sig="sig2")
    with pytest.raises(StaleApproval, match="newer revision"):
        service.approve(db, first, "raja")


# ---------------------------------------------------------------- reject and request more information
def test_reject_closes_and_leaves_the_lines_open(pair):
    db, first, _, lease, invoice = pair
    service.reject(db, first, "raja", "wrong contract")
    row = one(db, "SELECT status, close_reason FROM exceptions WHERE id = ?", first)
    assert row["status"] == "CLOSED_REJECTED" and row["close_reason"] == "wrong contract"
    assert one(db, "SELECT COUNT(*) FROM transactions WHERE effective_status = 'OPEN'")[0] == 2
    assert one(db, "SELECT decision FROM approvals WHERE subject_id = ?", first)[0] == "REJECT"


def test_request_info_stores_the_instruction_and_counts_rounds(pair):
    db, first, _, _, _ = pair
    assert service.request_info(db, first, "raja", "check the PO text") == 1
    row = one(db, "SELECT status, sme_instruction, loop_count FROM exceptions WHERE id = ?", first)
    assert (row["status"], row["sme_instruction"], row["loop_count"]) == ("INFO_REQUESTED", "check the PO text", 1)


def test_request_info_is_limited_to_two_rounds(pair):
    db, first, _, _, _ = pair
    for expected in (1, 2):
        assert service.request_info(db, first, "raja", f"round {expected}") == expected
        db.execute("UPDATE exceptions SET status = 'AWAITING_SME' WHERE id = ?", (first,))  # the agent answered again
        db.commit()
    with pytest.raises(DecisionError, match="limit"):
        service.request_info(db, first, "raja", "round 3")


def test_request_info_needs_an_instruction(pair):
    db, first, _, _, _ = pair
    with pytest.raises(DecisionError, match="instruction"):
        service.request_info(db, first, "raja", "   ")


# ---------------------------------------------------------------- saving the agent's result
def state(route="AWAITING_SME", key=INVOICE_KEY):
    return {
        "route": route, "problems": [], "run_ids": [7], "cost_usd": "0.002", "tool_calls": 3, "netting": {},
        "policy": {"sources": ["exception_catalog.md"]},
        "analysis": {"category_code": "E01", "confidence": 0.9, "rationale": "equal and opposite",
                     "evidence": [{"fact": "a", "supports": True}, {"fact": "b", "supports": False}],
                     "proposed_match_group_key": key, "cited_sources": ["exception_catalog.md#e01"]},
        "final": {"category_code": "E01", "confidence": 0.9, "score": 0.45, "flags": ["X"],
                  "proposed_match_group_key": key},
    }


def test_a_saved_analysis_fills_the_exception_and_waits_for_the_sme(db):
    tx = add_tx(db, "1000000001", "LEASING", -1000, "A")
    exc = add_exc(db, "1001|26001000|A", "A", [tx], status="NEW", category=None)
    started = service.begin_analysis(db, exc)
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", exc)[0] == "ANALYSING"
    assert service.save_analysis(db, exc, state(), started["lines_sig"]) == "SAVED"
    row = one(db, "SELECT * FROM exceptions WHERE id = ?", exc)
    assert row["status"] == "AWAITING_SME" and row["category_code"] == "E01" and row["confidence"] == 0.9
    assert row["evidence_score"] == 0.5 and row["final_score"] == 0.45 and row["proposed_group_key"] == INVOICE_KEY
    assert json.loads(row["evidence_json"])["flags"] == ["X"]
    assert one(db, "SELECT actor_type FROM audit_events WHERE event_type = 'EXCEPTION_ANALYSED'")[0] == "AGENT"


def test_a_result_for_a_changed_exception_is_discarded(db):
    tx = add_tx(db, "1000000001", "LEASING", -1000, "A")
    exc = add_exc(db, "1001|26001000|A", "A", [tx], status="NEW", category=None)
    started = service.begin_analysis(db, exc)
    add_exc(db, "1001|26001000|A", "A", [tx], status="NEW", corr="c2", previous=exc, sig="sig2", category=None)
    assert service.save_analysis(db, exc, state(), started["lines_sig"]) == "DISCARDED"
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", exc)[0] == "ANALYSING"
    assert one(db, "SELECT COUNT(*) FROM audit_events WHERE event_type = 'ANALYSIS_DISCARDED_STALE'")[0] == 1


def test_a_failed_analysis_is_stored_as_error_and_a_budget_stop_goes_back_to_new(db):
    tx = add_tx(db, "1000000001", "LEASING", -1000, "A")
    exc = add_exc(db, "1001|26001000|A", "A", [tx], status="NEW", category=None)
    started = service.begin_analysis(db, exc)
    assert service.save_analysis(db, exc, {"route": "ERROR", "problems": ["bad json"]}, started["lines_sig"]) == "ERROR"
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", exc)[0] == "ERROR"
    started = service.begin_analysis(db, exc)  # an ERROR exception can be analysed again
    assert service.save_analysis(db, exc, {"route": "BUDGET_STOP"}, started["lines_sig"]) == "BUDGET_STOP"
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", exc)[0] == "NEW"


def test_closed_exceptions_cannot_be_analysed(pair):
    db, first, _, _, _ = pair
    service.reject(db, first, "raja")
    with pytest.raises(DecisionError):
        service.begin_analysis(db, first)


def test_analyse_and_save_passes_the_sme_instruction_and_round(pair, monkeypatch):
    import reconmind.agent.graph as graph
    db, first, _, _, _ = pair
    service.request_info(db, first, "raja", "contract is CONT-12345")
    seen = {}

    def fake_run_agent(deps, exception_id, instruction="", loop=0, use_graph=True):
        seen.update(instruction=instruction, loop=loop)
        return state()

    monkeypatch.setattr(graph, "run_agent", fake_run_agent)
    outcome, _ = service.analyse_and_save(db, object(), first)
    assert outcome == "SAVED" and seen == {"instruction": "contract is CONT-12345", "loop": 1}
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", first)[0] == "AWAITING_SME"


def test_a_crashing_agent_leaves_the_exception_in_error(pair, monkeypatch):
    import reconmind.agent.graph as graph
    db, first, _, _, _ = pair
    db.execute("UPDATE exceptions SET status = 'NEW' WHERE id = ?", (first,))
    db.commit()

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr(graph, "run_agent", boom)
    with pytest.raises(RuntimeError):
        service.analyse_and_save(db, object(), first)
    assert one(db, "SELECT status FROM exceptions WHERE id = ?", first)[0] == "ERROR"


# ---------------------------------------------------------------- HELD rows
def test_held_row_decisions(db):
    release = add_tx(db, "1000000001", "LEASING", -100, "A", status="HELD")
    clear = add_tx(db, "1000000002", "LEASING", -100, "B", status="HELD")
    keep = add_tx(db, "1000000003", "LEASING", -100, "C", status="HELD")
    service.held_decision(db, release, "RELEASE_OPEN", "raja", "validated")
    service.held_decision(db, clear, "MARK_CLEARED", "raja")
    service.held_decision(db, keep, "KEEP_HELD", "raja")
    assert one(db, "SELECT effective_status, cleared_by FROM transactions WHERE id = ?", release)[:] == ("OPEN", None)
    assert one(db, "SELECT effective_status, cleared_by FROM transactions WHERE id = ?", clear)[:] == ("CLEARED", "SME")
    assert one(db, "SELECT effective_status FROM transactions WHERE id = ?", keep)[0] == "HELD"
    assert one(db, "SELECT COUNT(*) FROM approvals WHERE subject_type = 'HELD'")[0] == 3
    assert one(db, "SELECT COUNT(*) FROM status_history")[0] == 2
    assert [r["id"] for r in service.held_rows(db)] == [keep]


def test_held_decision_needs_a_held_original_line(db):
    open_tx = add_tx(db, "1000000001", "LEASING", -100, "A")
    with pytest.raises(DecisionError, match="not a held"):
        service.held_decision(db, open_tx, "RELEASE_OPEN", "raja")
    with pytest.raises(DecisionError, match="decision"):
        service.held_decision(db, open_tx, "DELETE", "raja")


# ---------------------------------------------------------------- reviewer name
def test_reviewer_identity_order(monkeypatch):
    monkeypatch.delenv("RECONMIND_REVIEWER", raising=False)
    assert reviewer_identity("  Anita ") == ("Anita", "typed")
    monkeypatch.setenv("RECONMIND_REVIEWER", "demo.user")
    assert reviewer_identity() == ("demo.user", "environment")
    monkeypatch.delenv("RECONMIND_REVIEWER")
    name, source = reviewer_identity()
    assert name and source == "os_login"
