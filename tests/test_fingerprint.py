"""Tests for reconmind.ingest.fingerprint and its agreement with the sample-data labels."""

from collections import Counter
from pathlib import Path

from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.fingerprint import fingerprint_basis, fingerprints_for, hash_key
from reconmind.ingest.readers import RawTable, read_table
from reconmind.ingest.validate import load_import_config, validate_table
from reconmind.synthetic.scenarios import build_dataset

ROOT = Path(__file__).resolve().parents[1]


def _config():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, ROOT / "config")
    return load_import_config(conn)


def _rows(*overrides):
    base = {
        "Company Code": "1001", "Account": "26001000", "Document Number": "100",
        "Document Type": "KR", "Posting Date": "2026-03-01", "Posting Period": "3",
        "Assignment": "A1", "Text": "t", "Amount in Local Currency": "50.00",
        "Amount in Document Currency": "50.00", "Currency": "EUR", "Reason Code": "",
        "User Name": "U",
    }
    rows = [{**base, **o} for o in overrides]
    table = RawTable(list(base.keys()), [(i + 2, r) for i, r in enumerate(rows)], "csv")
    return validate_table(table, _config()).rows


def test_the_importer_uses_the_same_row_identity_as_the_sample_labels():
    table = read_table(ROOT / "data" / "samples" / "sample_01_transactions.csv")
    rows = validate_table(table, _config()).rows
    ours = Counter(fingerprint_basis(r) for r in rows)
    expected = Counter(r.fingerprint_basis() for r in build_dataset(42).rows_01)
    assert ours == expected


def test_csv_and_xlsx_versions_of_a_file_have_the_same_fingerprints():
    config = _config()
    names = ("sample_01_transactions.csv", "sample_01_transactions.xlsx")
    keys = []
    for name in names:
        rows = validate_table(read_table(ROOT / "data" / "samples" / name), config).rows
        keys.append(sorted(fp for fp, _ in fingerprints_for(rows)))
    assert keys[0] == keys[1]


def test_identical_lines_get_different_occurrences_and_fingerprints():
    rows = _rows({}, {}, {"Document Number": "101"})
    keys = fingerprints_for(rows)
    assert [occ for _, occ in keys] == [1, 2, 1]
    assert len({fp for fp, _ in keys}) == 3


def test_reason_code_text_user_and_case_do_not_change_the_identity():
    first, second = _rows({}, {"Reason Code": "CLR", "Text": "other", "User Name": "X",
                               "Assignment": "a1"})
    assert fingerprint_basis(first) == fingerprint_basis(second)


def test_amount_company_document_and_year_do_change_the_identity():
    base, *others = _rows({}, {"Amount in Local Currency": "51.00"}, {"Document Number": "101"},
                          {"Posting Date": "2027-03-01"}, {"Company Code": "1002"})
    assert all(fingerprint_basis(o) != fingerprint_basis(base) for o in others)


def test_hash_is_stable_and_32_characters():
    assert hash_key("a|b", 1) == hash_key("a|b", 1)
    assert hash_key("a|b", 1) != hash_key("a|b", 2)
    assert len(hash_key("a|b", 1)) == 32
