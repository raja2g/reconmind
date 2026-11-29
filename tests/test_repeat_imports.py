"""Tests for repeat imports: counts rise, repeats are flagged, cleared rows never reopen."""

import json
from pathlib import Path

import pytest

from reconmind.db import repo
from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.store import import_file
from reconmind.synthetic.scenarios import build_dataset

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "data" / "samples"
HEADER = (
    "Company Code,Account,Document Number,Document Type,Posting Date,Posting Period,Assignment,"
    "Text,Amount in Local Currency,Amount in Document Currency,Currency,Reason Code,User Name\n"
)
EXPECTED = json.loads((SAMPLES / "expected_outcomes.json").read_text(encoding="utf-8"))


def _db():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    return conn


def _csv(tmp_path, name, *lines):
    path = tmp_path / name
    path.write_text(HEADER + "".join(line + "\n" for line in lines), encoding="utf-8")
    return path


def _line(doc="1", reason="", amount="-450.00"):
    return f"1001,26001000,{doc},AB,2026-03-01,3,A1,t,{amount},{amount},EUR,{reason},U"


def _tx(conn, doc, repeat=None):
    sql = "SELECT * FROM transactions WHERE document_number = ?"
    params = [doc]
    if repeat is not None:
        sql += " AND is_repeat = ?"
        params.append(repeat)
    return conn.execute(sql + " ORDER BY id", params).fetchall()


def test_importing_the_same_file_twice_raises_the_stored_count_but_not_the_unique_count():
    conn = _db()
    first = import_file(conn, SAMPLES / "sample_01_transactions.csv")
    second = import_file(conn, SAMPLES / "sample_02_repeat_import.csv")
    counts = repo.get_transaction_counts(conn)
    assert (counts["stored"], counts["unique"], counts["repeats"]) == (130, 65, 65)
    assert second.counts["rows_repeat"] == 65 and second.counts["rows_new"] == 0
    assert first.counts["rows_repeat"] == 0
    assert second.same_file_as_batch == first.batch_id
    assert first.same_file_as_batch is None


def test_counters_match_the_labels_for_every_sample_file_after_sample_01():
    for name in ("sample_02_repeat_import.csv", "sample_03_followup.csv",
                 "sample_01_transactions.xlsx"):
        conn = _db()
        import_file(conn, SAMPLES / "sample_01_transactions.csv")
        result = import_file(conn, SAMPLES / name)
        expected = EXPECTED["files"][name]["after_sample_01"]
        assert result.counts["rows_read"] == expected["rows_read"], name
        assert result.counts["rows_repeat"] == expected["rows_repeat"], name
        assert result.counts["rows_new"] == expected["rows_new"], name
        assert result.counts["rows_open"] == expected["source_open"], name
        assert result.counts["rows_cleared"] == expected["source_cleared"], name


def test_repeats_point_to_their_original_and_inherit_its_status():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    import_file(conn, SAMPLES / "sample_02_repeat_import.csv")
    pairs = conn.execute(
        "SELECT r.effective_status AS rs, o.effective_status AS os, o.is_repeat AS orig_repeat "
        "FROM transactions r JOIN transactions o ON r.repeat_of_id = o.id WHERE r.is_repeat = 1"
    ).fetchall()
    assert len(pairs) == 65
    assert all(p["rs"] == p["os"] and p["orig_repeat"] == 0 for p in pairs)


def test_a_locally_cleared_row_never_reopens_when_sap_still_shows_it_open():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    scenario = next(s for s in build_dataset(42).scenarios if s.name == "exact_one_to_one")
    for row in scenario.rows:  # simulate the rule engine clearing the pair (Day 6)
        conn.execute("UPDATE transactions SET effective_status='CLEARED', cleared_by='RULE_ENGINE' "
                     "WHERE document_number = ?", (row.doc_no,))
    conn.commit()
    import_file(conn, SAMPLES / "sample_03_followup.csv")  # contains these rows with blank codes
    for row in scenario.rows:
        repeat = _tx(conn, row.doc_no, repeat=1)[0]
        original = _tx(conn, row.doc_no, repeat=0)[0]
        assert repeat["effective_status"] == "CLEARED" and repeat["cleared_by"] == "RULE_ENGINE"
        assert original["effective_status"] == "CLEARED"
        assert repeat["source_reason_code"] == ""  # the file itself still says open


def test_a_source_cleared_row_stays_cleared_when_it_returns_with_a_blank_reason_code():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    import_file(conn, SAMPLES / "sample_03_followup.csv")
    scenario = next(s for s in build_dataset(42).scenarios if s.name == "source_cleared_variants")
    repeat = _tx(conn, scenario.rows[0].doc_no, repeat=1)[0]
    assert repeat["effective_status"] == "CLEARED" and repeat["cleared_by"] == "SOURCE"


def test_a_row_that_sap_clears_later_clears_the_open_original(tmp_path):
    conn = _db()
    first = import_file(conn, _csv(tmp_path, "a.csv", _line()))
    second = import_file(conn, _csv(tmp_path, "b.csv", _line(reason="CLR")))
    original, repeat = _tx(conn, "1")
    assert original["effective_status"] == "CLEARED" and original["cleared_by"] == "SOURCE"
    assert repeat["is_repeat"] == 1 and repeat["effective_status"] == "CLEARED"
    assert second.counts["originals_cleared_by_source"] == 1
    assert second.counts["rows_repeat"] == 1 and second.counts["rows_cleared"] == 1
    history = conn.execute("SELECT from_status, to_status, reason FROM status_history "
                           "WHERE transaction_id = ? ORDER BY id", (original["id"],)).fetchall()
    assert [(h["from_status"], h["to_status"]) for h in history] == [(None, "OPEN"), ("OPEN", "CLEARED")]
    assert f"batch {second.batch_id}" in history[1]["reason"]
    assert first.batch_id != second.batch_id


def test_a_held_original_is_not_cleared_by_a_later_clr(tmp_path):
    conn = _db()
    import_file(conn, _csv(tmp_path, "a.csv", _line(reason="PND")))
    second = import_file(conn, _csv(tmp_path, "b.csv", _line(reason="CLR")))
    original, repeat = _tx(conn, "1")
    assert original["effective_status"] == "HELD" and repeat["effective_status"] == "HELD"
    assert second.counts["originals_cleared_by_source"] == 0


def test_an_open_repeat_leaves_the_open_original_open(tmp_path):
    conn = _db()
    import_file(conn, _csv(tmp_path, "a.csv", _line()))
    import_file(conn, _csv(tmp_path, "b.csv", _line()))
    assert [r["effective_status"] for r in _tx(conn, "1")] == ["OPEN", "OPEN"]


def test_every_stored_row_has_a_history_entry_that_explains_it(tmp_path):
    conn = _db()
    import_file(conn, _csv(tmp_path, "a.csv", _line("1"), _line("2")))
    import_file(conn, _csv(tmp_path, "b.csv", _line("1"), _line("3")))
    assert conn.execute("SELECT COUNT(*) FROM status_history").fetchone()[0] == 4
    reasons = [r[0] for r in conn.execute(
        "SELECT reason FROM status_history WHERE reason LIKE '%repeat%'")]
    assert len(reasons) == 1 and "kept status OPEN" in reasons[0]


def test_changed_amount_or_document_is_a_new_row_not_a_repeat(tmp_path):
    conn = _db()
    import_file(conn, _csv(tmp_path, "a.csv", _line("1", amount="-450.00")))
    result = import_file(conn, _csv(tmp_path, "b.csv", _line("1", amount="-451.00")))
    assert result.counts["rows_repeat"] == 0 and result.counts["rows_new"] == 1


def test_treat_as_new_policy_stores_everything_as_new_rows():
    conn = _db()
    conn.execute("UPDATE config_params SET value = 'treat_as_new' WHERE key = 'duplicate_policy'")
    conn.commit()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    second = import_file(conn, SAMPLES / "sample_02_repeat_import.csv")
    counts = repo.get_transaction_counts(conn)
    assert (counts["stored"], counts["unique"], counts["repeats"]) == (130, 130, 0)
    assert second.counts["rows_repeat"] == 0


def test_unknown_duplicate_policy_is_refused_before_anything_is_stored():
    conn = _db()
    conn.execute("UPDATE config_params SET value = 'maybe' WHERE key = 'duplicate_policy'")
    conn.commit()
    with pytest.raises(repo.ConfigLookupError):
        import_file(conn, SAMPLES / "sample_01_transactions.csv")
    assert conn.execute("SELECT COUNT(*) FROM transactions").fetchone()[0] == 0


def test_a_repeat_in_a_different_file_format_is_recognised():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    result = import_file(conn, SAMPLES / "sample_01_transactions.xlsx")
    assert result.counts["rows_repeat"] == 65
    assert result.same_file_as_batch is None  # different bytes, same business rows


def test_transaction_counts_by_status_use_unique_rows_only():
    conn = _db()
    import_file(conn, SAMPLES / "sample_01_transactions.csv")
    import_file(conn, SAMPLES / "sample_02_repeat_import.csv")
    by_status = repo.get_transaction_counts(conn)["by_status"]
    assert by_status == {"OPEN": 57, "CLEARED": 2, "HELD": 2, "OUT_OF_SCOPE": 4}
