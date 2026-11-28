"""Tests for reconmind.ingest.store: all-or-nothing import, counters and audit of attempts."""

import hashlib
import json
import sqlite3
from pathlib import Path

import pytest

from reconmind.db.connection import connect, init_db
from reconmind.db.repo import ConfigLookupError
from reconmind.db.seed import seed_config
from reconmind.ingest.readers import ReaderError
from reconmind.ingest.store import file_sha256, import_file

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"
HEADER = (
    "Company Code,Account,Document Number,Document Type,Posting Date,Posting Period,Assignment,"
    "Text,Amount in Local Currency,Amount in Document Currency,Currency,Reason Code,User Name\n"
)


def _db(seed=True):
    conn = connect(":memory:")
    init_db(conn)
    if seed:
        seed_config(conn, ROOT / "config")
    return conn


def _count(conn, table):
    return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_sample_csv_import_matches_the_expected_counters():
    conn = _db()
    result = import_file(conn, SAMPLES / "sample_01_transactions.csv")
    expected = json.loads((SAMPLES / "expected_outcomes.json").read_text(encoding="utf-8"))
    fresh = expected["files"]["sample_01_transactions.csv"]["fresh_database"]
    assert result.status == "COMPLETED"
    assert result.counts["rows_read"] == fresh["rows_read"] == 65
    assert result.counts["rows_open"] == fresh["source_open"]
    assert result.counts["rows_cleared"] == fresh["source_cleared"]
    assert result.counts["rows_held"] == fresh["source_held"]
    assert result.counts["rows_out_of_scope"] == fresh["out_of_scope"]
    assert _count(conn, "transactions") == 65


def test_batch_record_matches_the_result_and_the_file_hash():
    conn = _db()
    path = SAMPLES / "sample_01_transactions.csv"
    result = import_file(conn, path)
    batch = conn.execute("SELECT * FROM import_batches WHERE id = ?", (result.batch_id,)).fetchone()
    assert batch["status"] == "COMPLETED" and batch["file_type"] == "csv"
    assert batch["file_name"] == path.name
    assert batch["file_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    assert (batch["rows_stored"], batch["rows_open"], batch["rows_cleared"]) == (65, 57, 2)
    assert file_sha256(path) == batch["file_sha256"]


def test_stored_rows_carry_status_and_source_values():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    cleared = conn.execute(
        "SELECT source_reason_code, cleared_by FROM transactions WHERE effective_status='CLEARED'"
    ).fetchall()
    assert len(cleared) == 2 and all(r["cleared_by"] == "SOURCE" for r in cleared)
    assert {r["source_reason_code"].strip().upper() for r in cleared} == {"CLR"}
    held = conn.execute(
        "SELECT source_reason_code FROM transactions WHERE effective_status='HELD'"
    ).fetchall()
    assert {r["source_reason_code"] for r in held} == {"PND", "XYZ"}
    whitespace_open = conn.execute(
        "SELECT COUNT(*) FROM transactions WHERE source_reason_code = '' AND effective_status='OPEN'"
    ).fetchone()[0]
    assert whitespace_open > 0  # whitespace-only codes are stored trimmed and treated as open


def test_csv_and_xlsx_imports_store_the_same_rows():
    csv_db, xlsx_db = _db(), _db()
    import_file(csv_db, SAMPLES / "sample_01_transactions.csv")
    import_file(xlsx_db, SAMPLES / "sample_01_transactions.xlsx")
    query = ("SELECT fingerprint, amount_minor, effective_status, posting_date, role "
             "FROM transactions ORDER BY fingerprint")
    assert [tuple(r) for r in csv_db.execute(query)] == [tuple(r) for r in xlsx_db.execute(query)]


def test_company_1003_amounts_come_from_the_document_currency_column():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    rows = conn.execute(
        "SELECT amount_minor, amount_column, currency FROM transactions "
        "WHERE company_code='1003' AND document_type='RE'"
    ).fetchall()
    assert [tuple(r) for r in rows] == [(100000, "Amount in Document Currency", "EUR")]


def test_yen_amounts_are_stored_without_decimals():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    amounts = sorted(r[0] for r in conn.execute(
        "SELECT amount_minor FROM transactions WHERE company_code='1004'"))
    assert amounts == [-1250000, -80000, 80500, 1250000]
    assert {r[0] for r in conn.execute(
        "SELECT currency_exponent FROM transactions WHERE company_code='1004'")} == {0}


def test_raw_json_keeps_the_original_cells():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    raw = [json.loads(r[0]) for r in conn.execute("SELECT raw_json FROM transactions")]
    assert all(set(r) >= {"Posting Date", "Reason Code", "Amount in Local Currency"} for r in raw)
    assert any("/" in r["Posting Date"] for r in raw)  # slash dates are preserved as received


def test_one_bad_row_rejects_the_whole_file_but_leaves_a_record(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text(
        HEADER
        + "1001,26001000,1,AB,2026-03-01,3,A1,t,-450.00,-450.00,EUR,,U\n"
        + "1001,26001000,2,KR,2026-03-15,3,A1,t,1.418.182,00,450.00,EUR,,U\n",
        encoding="utf-8",
    )
    # the bad amount contains a comma, so quote it to keep the CSV valid
    path.write_text(path.read_text(encoding="utf-8").replace("1.418.182,00", '"1.418.182,00"'),
                    encoding="utf-8")
    conn = _db()
    result = import_file(conn, path)
    assert result.status == "REJECTED" and result.total_errors == 1
    assert "Row 3" in result.errors[0]
    assert _count(conn, "transactions") == 0
    batch = conn.execute("SELECT status, errors, rows_stored FROM import_batches").fetchone()
    assert batch["status"] == "REJECTED" and "Row 3" in batch["errors"]
    assert batch["rows_stored"] == 0


def test_missing_and_unsupported_files_raise_and_record_nothing(tmp_path):
    conn = _db()
    with pytest.raises(ReaderError):
        import_file(conn, tmp_path / "nope.csv")
    other = tmp_path / "a.txt"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(ReaderError):
        import_file(conn, other)
    assert _count(conn, "import_batches") == 0


def test_import_without_seeded_config_fails_clearly():
    conn = _db(seed=False)
    with pytest.raises(ConfigLookupError):
        import_file(conn, SAMPLES / "sample_01_transactions.csv")
    assert _count(conn, "transactions") == 0


def test_a_database_failure_rolls_everything_back_and_records_a_failed_batch():
    conn = _db()
    conn.execute("ALTER TABLE transactions RENAME TO transactions_broken")
    with pytest.raises(sqlite3.OperationalError):
        import_file(conn, SAMPLES / "sample_01_transactions.csv")
    statuses = [r[0] for r in conn.execute("SELECT status FROM import_batches")]
    assert statuses == ["FAILED"]
    assert _count(conn, "transactions_broken") == 0


def test_followup_file_imports_with_its_own_counters():
    conn = _db()
    result = import_file(conn, SAMPLES / "sample_03_followup.csv")
    assert result.status == "COMPLETED"
    assert (result.counts["rows_read"], result.counts["rows_open"]) == (13, 13)
