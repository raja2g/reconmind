"""End-to-end tests of the reconciliation run against the expected outcomes from Day 2."""

import json
import sqlite3
from decimal import Decimal
from pathlib import Path

import pytest

from reconmind.db.audit import get_events
from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.rules.money import minor_to_decimal
from reconmind.rules.reconcile import apply_plan, plan_reconciliation, run_reconciliation

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"
LABELS = json.loads((SAMPLES / "expected_outcomes.json").read_text(encoding="utf-8"))
HEADER = (
    "Company Code,Account,Document Number,Document Type,Posting Date,Posting Period,Assignment,"
    "Text,Amount in Local Currency,Amount in Document Currency,Currency,Reason Code,User Name\n"
)


def _db():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    return conn


def _run_sample_01():
    conn = _db()
    batch = import_file(conn, SAMPLES / "sample_01_transactions.csv")
    summary = run_reconciliation(conn, batch.batch_id)
    return conn, summary


def _originals(conn, docs):
    marks = ",".join("?" * len(docs))
    return conn.execute(
        f"SELECT * FROM transactions WHERE is_repeat = 0 AND document_number IN ({marks})", list(docs)
    ).fetchall()


def _latest_exception(conn, group_key):
    return conn.execute(
        "SELECT * FROM exceptions WHERE group_key = ? ORDER BY id DESC LIMIT 1", (group_key,)
    ).fetchone()


def _exception_docs(conn, exception_id):
    rows = conn.execute(
        "SELECT t.document_number FROM exception_lines l JOIN transactions t "
        "ON t.id = l.transaction_id WHERE l.exception_id = ?", (exception_id,)).fetchall()
    return {r[0] for r in rows}


def _group_key_of_doc(conn, doc):
    r = conn.execute("SELECT company_code, gl_account, assignment FROM transactions "
                     "WHERE document_number = ? AND is_repeat = 0", (doc,)).fetchone()
    return f"{r['company_code']}|{r['gl_account']}|{r['assignment']}"


def _labels(kind):
    return [o for s in LABELS["scenarios"] for o in s["outcomes"] if o["outcome"] == kind]


def test_every_auto_clear_label_is_met():
    conn, _ = _run_sample_01()
    for outcome in _labels("AUTO_CLEARED"):
        rows = _originals(conn, outcome["documents"])
        assert rows and all(r["effective_status"] == "CLEARED" for r in rows), outcome
        assert all(r["cleared_by"] == "RULE_ENGINE" for r in rows), outcome
        group_ids = {r["match_group_id"] for r in rows}
        assert len(group_ids) == 1 and None not in group_ids, outcome
        match = conn.execute("SELECT * FROM match_groups WHERE id = ?", (group_ids.pop(),)).fetchone()
        assert match["match_type"] == outcome["match_type"], outcome
        assert match["auto_cleared"] == 1
        if outcome["match_type"] == "CROSS_ASSIGNMENT":
            assert match["basis"] == "AMOUNT+TEXT"


def test_every_exception_label_is_met():
    conn, summary = _run_sample_01()
    expected = _labels("EXCEPTION")
    assert summary.exceptions_created == len(expected) == 15
    assert conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0] == 15
    for outcome in expected:
        row = _latest_exception(conn, outcome["group_key"])
        assert row is not None, outcome
        assert row["rule_reason"] == outcome["rule_reason"], outcome
        assert row["suggested_category"] == outcome["suggested_category"], outcome
        assert row["status"] == "NEW" and row["revision_no"] == 1
        assert _exception_docs(conn, row["id"]) == set(outcome["documents"]), outcome
        if "diff" in outcome:
            diff = minor_to_decimal(row["diff_minor"], row["currency_exponent"])
            assert diff == Decimal(outcome["diff"]), outcome
        if "candidate_group_key" in outcome:
            candidates = json.loads(row["candidates_json"])
            assert [c["group_key"] for c in candidates] == [outcome["candidate_group_key"]]


def test_rows_cleared_in_the_source_held_or_out_of_scope_are_untouched():
    conn, _ = _run_sample_01()
    for kind, status in (("SOURCE_CLEARED", "CLEARED"), ("HELD", "HELD"),
                         ("OUT_OF_SCOPE", "OUT_OF_SCOPE")):
        for outcome in _labels(kind):
            rows = _originals(conn, outcome["documents"])
            assert rows and all(r["effective_status"] == status for r in rows), outcome
            assert all(r["match_group_id"] is None for r in rows)
    source = conn.execute("SELECT COUNT(*) FROM transactions WHERE cleared_by = 'SOURCE'").fetchone()[0]
    assert source == 2


def test_the_run_summary_and_counts_add_up():
    conn, summary = _run_sample_01()
    assert summary.matches_by_type == {"1:1": 5, "1:N": 1, "N:M": 1, "CROSS_ASSIGNMENT": 2}
    labelled_rows = sum(
        len(_originals(conn, o["documents"])) for o in _labels("AUTO_CLEARED"))
    assert summary.rows_cleared == labelled_rows == 23
    by_rule_engine = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE cleared_by = 'RULE_ENGINE'").fetchone()[0]
    assert by_rule_engine == 23
    open_rows = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE effective_status = 'OPEN'").fetchone()[0]
    assert open_rows == 57 - 23


def test_every_cleared_row_has_a_history_entry_naming_its_match_group():
    conn, _ = _run_sample_01()
    rows = conn.execute(
        "SELECT reason FROM status_history WHERE from_status = 'OPEN' AND to_status = 'CLEARED' "
        "AND actor = 'reconcile'").fetchall()
    assert len(rows) == 23 and all("match group" in r[0] for r in rows)


def test_a_second_run_changes_nothing():
    conn, _ = _run_sample_01()
    again = run_reconciliation(conn)
    assert again.rows_cleared == 0 and again.matches_by_type == {}
    assert again.exceptions_created == again.exceptions_revised == again.exceptions_resolved == 0
    assert again.exceptions_unchanged == 15
    assert conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0] == 15


def test_repeat_imports_do_not_disturb_the_result():
    conn, _ = _run_sample_01()
    import_file(conn, SAMPLES / "sample_02_repeat_import.csv")
    again = run_reconciliation(conn)
    assert again.rows_cleared == 0 and again.exceptions_unchanged == 15
    assert again.lines_considered == 57 - 23


def test_planning_writes_nothing():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    plan = plan_reconciliation(conn)
    assert len(plan.matches) == 9 and len(plan.specs) == 15
    for table in ("match_groups", "exceptions", "reconciliation_runs", "exception_lines"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE cleared_by = 'RULE_ENGINE'").fetchone()[0] == 0


def test_a_plan_that_no_longer_fits_the_database_rolls_back_completely():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    plan = plan_reconciliation(conn)
    victim = plan.matches[-1].tx_ids[0]
    conn.execute("UPDATE transactions SET effective_status = 'HELD' WHERE id = ?", (victim,))
    conn.commit()
    with pytest.raises(RuntimeError):
        apply_plan(conn, plan)
    for table in ("match_groups", "exceptions", "reconciliation_runs"):
        assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0
    assert conn.execute("SELECT COUNT(*) FROM transactions WHERE cleared_by = 'RULE_ENGINE'").fetchone()[0] == 0


def test_audit_events_carry_the_exception_correlation_id():
    conn, _ = _run_sample_01()
    created = get_events(conn, event_type="EXCEPTION_CREATED", limit=100)
    assert len(created) == 15
    ids = {r["correlation_id"] for r in conn.execute("SELECT correlation_id FROM exceptions")}
    assert {e["correlation_id"] for e in created} == ids
    assert len(get_events(conn, event_type="RECONCILIATION_COMPLETED")) == 1
    run = conn.execute("SELECT * FROM reconciliation_runs").fetchone()
    assert run["finished_at"] is not None and json.loads(run["counts_json"])["rows_cleared"] == 23


def test_the_follow_up_file_resolves_revises_and_adds_exceptions():
    conn, _ = _run_sample_01()
    import_file(conn, SAMPLES / "sample_02_repeat_import.csv")
    batch = import_file(conn, SAMPLES / "sample_03_followup.csv")
    summary = run_reconciliation(conn, batch.batch_id)
    assert (summary.exceptions_resolved, summary.exceptions_revised) == (1, 1)
    assert summary.exceptions_created == 1 and summary.exceptions_unchanged == 13
    assert summary.matches_by_type == {"1:1": 2}
    for outcome in LABELS["followup_outcomes"]:
        docs = outcome["documents"]
        key = _group_key_of_doc(conn, docs[0])
        row = _latest_exception(conn, key)
        kind = outcome["outcome"]
        if kind == "REPEAT_STAYS_CLEARED":
            repeats = conn.execute(
                f"SELECT * FROM transactions WHERE is_repeat = 1 AND document_number IN "
                f"({','.join('?' * len(docs))})", docs).fetchall()
            assert repeats and all(r["effective_status"] == "CLEARED" for r in repeats), outcome
        elif kind == "REPEAT_EXCEPTION_UNCHANGED":
            assert row["revision_no"] == 1 and row["status"] == "NEW"
        elif kind == "RESOLVED_BY_MATCH":
            assert row["status"] == "RESOLVED_BY_MATCH" and row["close_reason"] == "MATCHED"
            assert all(r["effective_status"] == "CLEARED" for r in _originals(conn, docs))
        elif kind == "EXCEPTION_REVISED":
            assert row["revision_no"] == outcome["revision_no"] and row["status"] == "NEW"
            assert row["rule_reason"] == outcome["rule_reason"]
            assert row["suggested_category"] == outcome["suggested_category"]
            assert _exception_docs(conn, row["id"]) == set(docs)
        elif kind == "AUTO_CLEARED":
            rows = _originals(conn, docs)
            assert all(r["effective_status"] == "CLEARED" for r in rows)
        elif kind == "EXCEPTION":
            assert row["rule_reason"] == outcome["rule_reason"] and row["revision_no"] == 1
            assert row["suggested_category"] == outcome["suggested_category"]
    resolved = get_events(conn, event_type="EXCEPTION_RESOLVED")
    revised = get_events(conn, event_type="EXCEPTION_REVISED")
    assert len(resolved) == 1 and len(revised) == 1


def test_a_waiting_sme_card_keeps_its_status_when_the_lines_change():
    conn, _ = _run_sample_01()
    key = next(o["group_key"] for o in _labels("EXCEPTION")
               if o["rule_reason"] == "NO_LEASING_SIDE" and "CTR-1002-013" in o["group_key"])
    conn.execute("UPDATE exceptions SET status = 'AWAITING_SME' WHERE group_key = ?", (key,))
    conn.commit()
    import_file(conn, SAMPLES / "sample_03_followup.csv")
    run_reconciliation(conn)
    row = _latest_exception(conn, key)
    assert row["revision_no"] == 2 and row["status"] == "AWAITING_SME"


def test_a_closed_exception_does_not_reappear_unless_its_lines_change(tmp_path):
    conn, _ = _run_sample_01()
    key = next(o["group_key"] for o in _labels("EXCEPTION") if "CTR-1002-013" in o["group_key"])
    conn.execute("UPDATE exceptions SET status = 'CLOSED_APPROVED', closed_at = '2026-01-01' "
                 "WHERE group_key = ?", (key,))
    conn.commit()
    unchanged = run_reconciliation(conn)
    assert unchanged.exceptions_suppressed == 1 and unchanged.exceptions_created == 0
    assert conn.execute("SELECT COUNT(*) FROM exceptions WHERE group_key = ?", (key,)).fetchone()[0] == 1

    import_file(conn, SAMPLES / "sample_03_followup.csv")  # adds an invoice to this group
    changed = run_reconciliation(conn)
    rows = conn.execute("SELECT * FROM exceptions WHERE group_key = ? ORDER BY id", (key,)).fetchall()
    assert len(rows) == 2 and changed.exceptions_created == 2  # this group plus the new lone lease
    assert rows[1]["revision_no"] == 2 and rows[1]["previous_exception_id"] == rows[0]["id"]
    assert rows[0]["status"] == "CLOSED_APPROVED"  # the closed one is never reopened


def test_an_exception_is_resolved_when_its_lines_are_cleared_in_sap():
    conn, _ = _run_sample_01()
    key = next(o["group_key"] for o in _labels("EXCEPTION") if "CTR-1001-024" in o["group_key"])
    conn.execute("UPDATE transactions SET effective_status = 'CLEARED', cleared_by = 'SOURCE' "
                 "WHERE assignment = 'CTR-1001-024'")
    conn.commit()
    summary = run_reconciliation(conn)
    row = _latest_exception(conn, key)
    assert summary.exceptions_resolved == 1
    assert row["status"] == "RESOLVED_BY_MATCH" and row["close_reason"] == "NO_LONGER_OPEN"


def test_deactivating_a_company_removes_it_from_reconciliation():
    conn, _ = _run_sample_01()
    conn.execute("UPDATE config_matrix SET active = 0 WHERE company_code = '1004'")
    conn.commit()
    summary = run_reconciliation(conn)
    assert summary.exceptions_resolved == 1  # the yen price difference leaves scope
    assert summary.exceptions_created == 0


def test_without_the_corroboration_rule_the_amount_only_pair_is_cleared():
    conn = _db()
    conn.execute("UPDATE config_params SET value = 'false' WHERE key = 'require_text_corroboration'")
    conn.commit()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    summary = run_reconciliation(conn)
    assert summary.matches_by_type["CROSS_ASSIGNMENT"] == 3
    assert summary.exceptions_created == 13
    basis = {r[0] for r in conn.execute("SELECT basis FROM match_groups WHERE match_type = 'CROSS_ASSIGNMENT'")}
    assert basis == {"AMOUNT+TEXT", "AMOUNT"}


def test_a_stricter_netting_cap_turns_a_match_into_an_exception():
    conn = _db()
    conn.execute("UPDATE config_params SET value = '1' WHERE key = 'netting_max_lines_per_side'")
    conn.commit()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    summary = run_reconciliation(conn)
    assert "1:N" not in summary.matches_by_type and "N:M" not in summary.matches_by_type


def test_matching_never_crosses_companies_in_the_database(tmp_path):
    path = tmp_path / "cross.csv"
    path.write_text(
        HEADER
        + "1001,26001000,1,AB,2026-03-01,3,SHARED,t,-450.00,-450.00,EUR,,U\n"
        + "1002,26001000,2,KR,2026-03-15,3,SHARED,t,450.00,450.00,EUR,,U\n"
        + "1001,26001000,3,KR,2026-03-15,3,OTHER,t,450.00,450.00,EUR,,U\n",
        encoding="utf-8",
    )
    conn = _db()
    import_file(conn, path)
    summary = run_reconciliation(conn)
    assert summary.matches_by_type == {} and summary.rows_cleared == 0
    assert summary.exceptions_created == 3
