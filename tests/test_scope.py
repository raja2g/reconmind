"""Tests for reconmind.rules.scope: which rows may be reconciled, and how they are grouped."""

from pathlib import Path

import pytest

from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.rules.model import Line, ScopeViolation
from reconmind.rules.scope import assert_same_scope, group_lines, load_open_lines

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"


def _db():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    return conn


def _line(tx_id=1, company="1001", gl="26001000", assignment="A", doc="1", amount=-100):
    from datetime import date

    return Line(tx_id, company, gl, assignment, doc, "AB", "LEASING", date(2026, 3, 1), 3,
                "t", "EUR", 2, amount)


def test_only_open_in_scope_rows_are_loaded():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    lines = load_open_lines(conn)
    assert len(lines) == 57  # 65 rows minus 2 cleared, 2 held and 4 out of scope
    assert all(line.company_code in {"1001", "1002", "1003", "1004"} for line in lines)


def test_repeat_rows_are_not_loaded_twice():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    import_file(conn, SAMPLES / "sample_02_repeat_import.csv")
    assert len(load_open_lines(conn)) == 57


def test_locally_cleared_rows_are_not_loaded():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    conn.execute("UPDATE transactions SET effective_status='CLEARED', cleared_by='RULE_ENGINE' "
                 "WHERE document_number = '1000000001'")
    assert len(load_open_lines(conn)) == 56


def test_a_deactivated_matrix_row_removes_its_rows_from_scope():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    conn.execute("UPDATE config_matrix SET active = 0 WHERE company_code = '1002'")
    lines = load_open_lines(conn)
    assert all(line.company_code != "1002" for line in lines)
    assert len(lines) < 57


def test_groups_are_keyed_and_sorted_by_company_gl_assignment():
    lines = [_line(1, company="1002", assignment="B"), _line(2, assignment="Z"),
             _line(3, assignment="A"), _line(4, assignment="A", doc="2")]
    groups = group_lines(lines)
    assert list(groups) == ["1001|26001000|A", "1001|26001000|Z", "1002|26001000|B"]
    assert len(groups["1001|26001000|A"]) == 2


def test_mixed_scope_is_refused():
    assert_same_scope([_line(1), _line(2, doc="2")])  # same scope is fine
    for other in (_line(2, company="1002"), _line(2, gl="26002000"), _line(2, assignment="B")):
        with pytest.raises(ScopeViolation):
            assert_same_scope([_line(1), other])
