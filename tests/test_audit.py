"""Tests for reconmind.db.audit, the append-only triggers and the schema upgrade."""

import json
import sqlite3
from pathlib import Path

import pytest

from reconmind.db.audit import get_events, log_event
from reconmind.db.connection import SCHEMA_VERSION, connect, get_schema_version, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.logging_setup import correlation_scope

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"


def _db():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    return conn


def test_log_event_stores_the_details_and_the_current_correlation_id():
    conn = _db()
    with correlation_scope("case-42"):
        event_id = log_event(conn, "TEST", "SYSTEM", "me", {"a": 1})
    conn.commit()
    row = conn.execute("SELECT * FROM audit_events WHERE id = ?", (event_id,)).fetchone()
    assert row["correlation_id"] == "case-42" and row["event_type"] == "TEST"
    assert json.loads(row["details_json"]) == {"a": 1}
    assert [r["id"] for r in get_events(conn, correlation_id="case-42")] == [event_id]
    assert get_events(conn, event_type="OTHER") == []


def test_audit_events_cannot_be_updated_or_deleted():
    conn = _db()
    log_event(conn, "TEST", "SYSTEM", "me")
    conn.commit()
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE audit_events SET actor = 'someone else'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_events")
    assert conn.execute("SELECT COUNT(*) FROM audit_events").fetchone()[0] == 1


def test_status_history_cannot_be_updated_or_deleted():
    conn = _db()
    import_file(conn, SAMPLES / "sample_03_followup.csv")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("UPDATE status_history SET reason = 'edited'")
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM status_history")
    assert conn.execute("SELECT COUNT(*) FROM status_history").fetchone()[0] == 13


def test_the_database_validates_the_actor_type():
    conn = _db()
    with pytest.raises(sqlite3.IntegrityError):
        log_event(conn, "TEST", "ROBOT", "me")


def test_a_completed_import_writes_one_audit_event_with_the_counters():
    conn = _db()
    with correlation_scope("import-1"):
        result = import_file(conn, SAMPLES / "sample_01_transactions.csv")
    event = get_events(conn, event_type="IMPORT_COMPLETED")[0]
    details = json.loads(event["details_json"])
    assert event["correlation_id"] == "import-1"
    assert details["batch_id"] == result.batch_id and details["rows_read"] == 65
    assert details["sha256"] == result.sha256 and details["policy"] == "flag_and_exclude"


def test_a_rejected_import_is_audited_and_stores_no_transactions(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("Company Code,Account\n1001,1\n", encoding="utf-8")
    conn = _db()
    result = import_file(conn, bad)
    event = get_events(conn, event_type="IMPORT_REJECTED")[0]
    assert json.loads(event["details_json"])["batch_id"] == result.batch_id
    assert "Missing column" in json.loads(event["details_json"])["first_error"]
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0


def test_a_failed_import_is_audited_and_rolled_back():
    conn = _db()
    conn.execute("ALTER TABLE transactions RENAME TO transactions_broken")
    with pytest.raises(sqlite3.OperationalError):
        import_file(conn, SAMPLES / "sample_01_transactions.csv")
    assert len(get_events(conn, event_type="IMPORT_FAILED")) == 1
    assert get_events(conn, event_type="IMPORT_COMPLETED") == []


def test_an_old_version_1_database_is_upgraded_with_the_triggers():
    conn = connect(":memory:")
    init_db(conn)
    for name in ("audit_events_no_update", "audit_events_no_delete",
                 "status_history_no_update", "status_history_no_delete"):
        conn.execute(f"DROP TRIGGER {name}")
    conn.execute("PRAGMA user_version = 1")
    log_event(conn, "OLD", "SYSTEM", "me")
    conn.commit()
    init_db(conn)
    assert get_schema_version(conn) == SCHEMA_VERSION == 2
    with pytest.raises(sqlite3.DatabaseError):
        conn.execute("DELETE FROM audit_events")
