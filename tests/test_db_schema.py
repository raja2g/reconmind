"""Tests for reconmind.db.connection and schema.sql."""

import sqlite3

import pytest

from reconmind.db.connection import (
    SCHEMA_VERSION,
    SchemaVersionError,
    connect,
    get_schema_version,
    init_db,
    transaction,
)

EXPECTED_TABLES = {
    "agent_runs", "approvals", "audit_events", "config_currency", "config_doctype",
    "config_matrix", "config_params", "eval_cases", "eval_results", "eval_runs",
    "exception_lines", "exceptions", "import_batches", "match_groups",
    "reconciliation_runs", "status_history", "transactions",
    "config_exception_catalog", "config_llm_prices", "llm_cache",
}


def _tables(conn):
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
    ).fetchall()
    return {r["name"] for r in rows}


def _batch(conn):
    cur = conn.execute(
        "INSERT INTO import_batches (file_name, file_type, file_sha256) VALUES ('a.csv','csv','x')"
    )
    return cur.lastrowid


def _insert_tx(conn, batch_id, status="OPEN"):
    conn.execute(
        "INSERT INTO transactions (batch_id,row_no,fingerprint,company_code,gl_account,"
        "document_number,document_type,posting_date,currency,amount_column,amount_minor,"
        "currency_exponent,effective_status,raw_json) "
        "VALUES (?,1,'f','1001','26001000','D1','AB','2026-01-01','EUR','Amount',-100,2,?,'{}')",
        (batch_id, status),
    )


def test_init_creates_all_tables_and_sets_version():
    conn = connect(":memory:")
    init_db(conn)
    assert _tables(conn) == EXPECTED_TABLES
    assert get_schema_version(conn) == SCHEMA_VERSION


def test_init_twice_is_safe():
    conn = connect(":memory:")
    init_db(conn)
    init_db(conn)
    assert _tables(conn) == EXPECTED_TABLES


def test_newer_database_is_refused():
    conn = connect(":memory:")
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    with pytest.raises(SchemaVersionError):
        init_db(conn)


def test_foreign_keys_are_enforced():
    conn = connect(":memory:")
    init_db(conn)
    with pytest.raises(sqlite3.IntegrityError):
        _insert_tx(conn, batch_id=999)


def test_check_constraint_rejects_unknown_status():
    conn = connect(":memory:")
    init_db(conn)
    batch_id = _batch(conn)
    _insert_tx(conn, batch_id, status="OPEN")  # valid row works
    with pytest.raises(sqlite3.IntegrityError):
        _insert_tx(conn, batch_id, status="WEIRD")


def test_transaction_rolls_back_on_error():
    conn = connect(":memory:")
    init_db(conn)
    with pytest.raises(RuntimeError):
        with transaction(conn):
            _batch(conn)
            raise RuntimeError("boom")
    assert conn.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 0


def test_transaction_commits_on_success():
    conn = connect(":memory:")
    init_db(conn)
    with transaction(conn):
        _batch(conn)
    assert conn.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0] == 1


def test_file_database_uses_wal_mode(tmp_path):
    conn = connect(tmp_path / "sub" / "test.db")
    try:
        mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
        assert mode.lower() == "wal"
    finally:
        conn.close()


def test_a_version_2_database_with_empty_exception_tables_is_upgraded_to_version_3():
    conn = connect(":memory:")
    init_db(conn)
    conn.execute("PRAGMA user_version = 2")
    init_db(conn)
    assert get_schema_version(conn) == SCHEMA_VERSION
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(exceptions)")}
    assert {"diff_minor", "candidates_json", "close_reason", "last_run_id"} <= columns


def test_an_upgrade_that_would_destroy_exception_rows_is_refused():
    conn = connect(":memory:")
    init_db(conn)
    conn.execute(
        "INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, assignment, "
        "rule_reason, lines_sig) VALUES ('c', 'g', '1001', '1', 'A', 'AMOUNT_DIFF', 's')"
    )
    conn.execute("PRAGMA user_version = 2")
    conn.commit()
    with pytest.raises(SchemaVersionError):
        init_db(conn)
    assert conn.execute("SELECT COUNT(*) FROM exceptions").fetchone()[0] == 1


def test_the_database_validates_exception_reasons_and_statuses():
    conn = connect(":memory:")
    init_db(conn)
    insert = ("INSERT INTO exceptions (correlation_id, group_key, company_code, gl_account, "
              "assignment, rule_reason, lines_sig, status) VALUES (?, 'g', '1001', '1', 'A', ?, 's', ?)")
    conn.execute(insert, ("a", "MIXED_CURRENCY_DOCUMENT", "NEW"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("b", "MADE_UP", "NEW"))
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(insert, ("c", "AMOUNT_DIFF", "DONE"))
