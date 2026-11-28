"""Tests for reconmind.ingest.readers."""

from datetime import datetime

import pytest
from openpyxl import Workbook

from reconmind.ingest.readers import ReaderError, file_type_of, read_table


def test_csv_keeps_whitespace_and_does_not_turn_na_into_missing(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("Assignment,Reason Code,Text\nNA,   ,hello\n", encoding="utf-8")
    table = read_table(path)
    assert table.file_type == "csv"
    assert table.headers == ["Assignment", "Reason Code", "Text"]
    row_no, cells = table.rows[0]
    assert row_no == 2
    assert cells == {"Assignment": "NA", "Reason Code": "   ", "Text": "hello"}


def test_csv_with_bom_and_padded_headers(tmp_path):
    path = tmp_path / "a.csv"
    path.write_text("\ufeff Company Code ,Account\n1001,26001000\n", encoding="utf-8")
    table = read_table(path)
    assert table.headers == ["Company Code", "Account"]


def test_xlsx_keeps_native_types_and_prefers_the_dump_sheet(tmp_path):
    path = tmp_path / "a.xlsx"
    workbook = Workbook()
    workbook.active.title = "Other"
    workbook.active.append(["wrong"])
    dump = workbook.create_sheet("Dump")
    dump.append(["Company Code", "Posting Date", "Amount"])
    dump.append([1001, datetime(2026, 3, 1), -450.5])
    dump.append([1002, "20/4/2026", "1,234.56-"])
    workbook.save(path)
    table = read_table(path)
    assert table.file_type == "xlsx"
    assert table.headers == ["Company Code", "Posting Date", "Amount"]
    first = table.rows[0][1]
    assert first["Company Code"] == 1001 and isinstance(first["Company Code"], int)
    assert isinstance(first["Posting Date"], datetime)
    assert first["Amount"] == -450.5
    assert table.rows[1][1]["Posting Date"] == "20/4/2026"


def test_xlsx_empty_cells_become_empty_text(tmp_path):
    path = tmp_path / "a.xlsx"
    workbook = Workbook()
    workbook.active.append(["A", "B"])
    workbook.active.append([1, None])
    workbook.save(path)
    assert read_table(path).rows[0][1]["B"] == ""


def test_problem_files_raise_reader_errors(tmp_path):
    with pytest.raises(ReaderError):
        read_table(tmp_path / "missing.csv")
    empty = tmp_path / "empty.csv"
    empty.write_bytes(b"")
    with pytest.raises(ReaderError):
        read_table(empty)
    other = tmp_path / "a.txt"
    other.write_text("x", encoding="utf-8")
    with pytest.raises(ReaderError):
        read_table(other)
    broken = tmp_path / "broken.xlsx"
    broken.write_bytes(b"this is not a zip file")
    with pytest.raises(ReaderError):
        read_table(broken)


def test_file_type_detection_is_case_insensitive(tmp_path):
    assert file_type_of(tmp_path / "A.CSV") == "csv"
    assert file_type_of(tmp_path / "a.XLSX") == "xlsx"
