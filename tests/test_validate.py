"""Tests for reconmind.ingest.validate."""

from datetime import date
from decimal import Decimal
from pathlib import Path

from reconmind.db.connection import connect, init_db
from reconmind.db.seed import seed_config
from reconmind.ingest.readers import RawTable
from reconmind.ingest.validate import (
    MAX_ERRORS_KEPT,
    classify_status,
    load_import_config,
    validate_table,
)

CONFIG_DIR = Path(__file__).resolve().parents[1] / "config"


def _config():
    conn = connect(":memory:")
    init_db(conn)
    seed_config(conn, CONFIG_DIR)
    return load_import_config(conn)


def _row(**override):
    base = {
        "Company Code": "1001", "Account": "26001000", "Document Number": "1000000001",
        "Document Type": "AB", "Posting Date": "2026-03-01", "Posting Period": "3",
        "Assignment": " ctr-1 ", "Text": " Lease ", "Amount in Local Currency": "-450.00",
        "Amount in Document Currency": "-450.00", "Currency": "EUR", "Reason Code": "",
        "User Name": "USER_A",
    }
    base.update(override)
    return base


def _table(*rows):
    return RawTable(list(rows[0].keys()), [(i + 2, r) for i, r in enumerate(rows)], "csv")


def test_a_valid_row_is_fully_normalised():
    result = validate_table(_table(_row()), _config())
    assert result.ok
    row = result.rows[0]
    assert row.company_code == "1001" and row.gl_account == "26001000"
    assert row.assignment == "CTR-1" and row.text == "Lease"
    assert row.role == "LEASING" and row.effective_status == "OPEN"
    assert row.amount == Decimal("-450.00") and row.amount_minor == -45000
    assert row.posting_date == date(2026, 3, 1) and row.posting_period == 3
    assert row.raw["Assignment"] == " ctr-1 "  # the audit copy keeps the original


def test_status_rules():
    assert classify_status(True, "") == ("OPEN", None)
    assert classify_status(True, "   ") == ("OPEN", None)
    assert classify_status(True, "CLR") == ("CLEARED", "SOURCE")
    assert classify_status(True, " clr ") == ("CLEARED", "SOURCE")
    assert classify_status(True, "PND") == ("HELD", None)
    assert classify_status(False, "") == ("OUT_OF_SCOPE", None)
    assert classify_status(False, "CLR") == ("OUT_OF_SCOPE", None)  # scope is checked first


def test_statuses_in_a_table():
    rows = [
        _row(),
        _row(**{"Reason Code": "clr "}),
        _row(**{"Reason Code": "XYZ"}),
        _row(**{"Company Code": "9999"}),
        _row(**{"Account": "99999999"}),
    ]
    result = validate_table(_table(*rows), _config())
    assert [r.effective_status for r in result.rows] == [
        "OPEN", "CLEARED", "HELD", "OUT_OF_SCOPE", "OUT_OF_SCOPE"
    ]
    assert result.rows[1].cleared_by == "SOURCE"
    assert result.rows[2].source_reason_code == "XYZ"


def test_company_1003_uses_the_document_currency_column():
    row = _row(**{
        "Company Code": "1003", "Document Type": "RE",
        "Amount in Local Currency": "-7,460.00", "Amount in Document Currency": "-1,000.00",
    })
    parsed = validate_table(_table(row), _config()).rows[0]
    assert parsed.amount == Decimal("-1000.00")
    assert parsed.amount_column == "Amount in Document Currency"
    assert parsed.role == "INVOICE"


def test_out_of_scope_rows_use_the_default_amount_column():
    row = _row(**{"Company Code": "9999", "Amount in Local Currency": "-12.00",
                  "Amount in Document Currency": "-99.00"})
    parsed = validate_table(_table(row), _config()).rows[0]
    assert parsed.amount == Decimal("-12.00")


def test_zero_decimal_currency():
    good = _row(**{"Company Code": "1004", "Account": "26002000", "Currency": "JPY",
                   "Amount in Local Currency": "1,250,000"})
    bad = _row(**{"Company Code": "1004", "Account": "26002000", "Currency": "JPY",
                  "Amount in Local Currency": "1250000.50"})
    assert validate_table(_table(good), _config()).rows[0].amount_minor == 1250000
    assert not validate_table(_table(bad), _config()).ok


def test_all_errors_are_collected_with_row_numbers():
    rows = [
        _row(**{"Amount in Local Currency": "1.418.182,00"}),
        _row(),
        _row(**{"Posting Date": "31/02/2026", "Posting Period": "99"}),
        _row(**{"Currency": "XXX"}),
    ]
    result = validate_table(_table(*rows), _config())
    assert not result.ok and result.total_errors == 4
    text = "\n".join(result.errors)
    assert "Row 2" in text and "Row 4" in text and "Row 5" in text and "Row 3" not in text
    assert result.rows == [] or len(result.rows) == 1  # row 3 was valid


def test_missing_required_column_stops_validation():
    row = _row()
    del row["Reason Code"]
    result = validate_table(_table(row), _config())
    assert result.errors == ["Missing column: Reason Code"]
    assert result.rows == []


def test_missing_amount_column_is_reported_once_for_the_whole_file():
    rows = []
    for number in ("1", "2", "3"):
        row = _row(**{"Company Code": "1003", "Document Type": "RE", "Document Number": number})
        del row["Amount in Document Currency"]
        rows.append(row)
    result = validate_table(_table(*rows), _config())
    assert result.total_errors == 1
    assert "Amount in Document Currency" in result.errors[0]


def test_blank_rows_and_total_rows_are_skipped():
    blank = {key: "" for key in _row()}
    total = _row(**{"Document Number": "", "Document Type": "", "Amount in Local Currency": "5.00"})
    result = validate_table(_table(_row(), blank, total), _config())
    assert result.ok and len(result.rows) == 1 and result.rows_skipped == 2


def test_missing_document_number_or_type_alone_is_an_error():
    assert not validate_table(_table(_row(**{"Document Number": ""})), _config()).ok
    assert not validate_table(_table(_row(**{"Document Type": ""})), _config()).ok


def test_unknown_document_type_is_stored_without_a_role():
    parsed = validate_table(_table(_row(**{"Document Type": "zz"})), _config()).rows[0]
    assert parsed.document_type == "ZZ" and parsed.role is None


def test_numeric_cells_from_excel_are_accepted():
    row = _row(**{"Company Code": 1001, "Account": 26001000, "Document Number": 1000000001,
                  "Posting Period": 3, "Posting Date": date(2026, 3, 1),
                  "Amount in Local Currency": -450.0})
    parsed = validate_table(_table(row), _config()).rows[0]
    assert parsed.document_number == "1000000001" and parsed.amount_minor == -45000


def test_headers_match_case_insensitively():
    row = {key.lower(): value for key, value in _row().items()}
    assert validate_table(_table(row), _config()).ok


def test_ambiguous_slash_dates_follow_the_config():
    parsed = validate_table(_table(_row(**{"Posting Date": "03/04/2026"})), _config()).rows[0]
    assert parsed.posting_date == date(2026, 4, 3)  # config date_order is dmy


def test_only_the_first_errors_are_kept_but_all_are_counted():
    rows = [_row(**{"Posting Period": "x"}) for _ in range(MAX_ERRORS_KEPT + 10)]
    result = validate_table(_table(*rows), _config())
    assert result.total_errors == MAX_ERRORS_KEPT + 10
    assert len(result.errors) == MAX_ERRORS_KEPT
