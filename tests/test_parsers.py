"""Tests for reconmind.ingest.parsers."""

from datetime import date, datetime
from decimal import Decimal

import pytest

from reconmind.ingest.parsers import ParseError, cell_text, parse_amount, parse_date, parse_period


def test_amount_formats_are_all_understood():
    assert parse_amount("1,234.56", 2) == Decimal("1234.56")
    assert parse_amount("-1,234.56", 2) == Decimal("-1234.56")
    assert parse_amount("1,234.56-", 2) == Decimal("-1234.56")  # SAP trailing minus
    assert parse_amount("  450 ", 2) == Decimal("450.00")
    assert parse_amount("+12.5", 2) == Decimal("12.50")


def test_numeric_cells_keep_exact_decimals():
    assert parse_amount(1234.56, 2) == Decimal("1234.56")
    assert parse_amount(-7460.0, 2) == Decimal("-7460.00")
    assert parse_amount(1234.5600000000002, 2) == Decimal("1234.56")  # float noise
    assert parse_amount(-450, 2) == Decimal("-450.00")
    assert parse_amount(Decimal("10.5"), 2) == Decimal("10.50")


def test_amount_result_has_exactly_the_currency_decimals():
    assert str(parse_amount("5", 2)) == "5.00"
    assert str(parse_amount("1,250,000", 0)) == "1250000"
    assert str(parse_amount("80,000-", 0)) == "-80000"
    assert str(parse_amount("1.250", 3)) == "1.250"


def test_bad_amounts_are_rejected():
    for bad in ["", "  ", "abc", "1.418.182,00", "1,418,182,00", "12,34", "--5", "1,234.56--",
                "-5-", "1e3", True]:
        with pytest.raises(ParseError):
            parse_amount(bad, 2)
    with pytest.raises(ParseError):
        parse_amount(float("nan"), 2)


def test_more_decimals_than_the_currency_are_rejected_not_rounded():
    with pytest.raises(ParseError):
        parse_amount("100.001", 2)
    with pytest.raises(ParseError):
        parse_amount("1250000.50", 0)
    assert parse_amount("100.00", 0) == Decimal("100")  # trailing zeros are harmless


def test_date_formats_are_all_understood():
    assert parse_date("2026-03-05") == date(2026, 3, 5)
    assert parse_date("2026-03-05 00:00:00") == date(2026, 3, 5)
    assert parse_date("20/4/2026") == date(2026, 4, 20)
    assert parse_date("3/21/2026") == date(2026, 3, 21)
    assert parse_date("31.08.2026") == date(2026, 8, 31)
    assert parse_date(datetime(2026, 1, 2, 3, 4)) == date(2026, 1, 2)
    assert parse_date(date(2026, 1, 2)) == date(2026, 1, 2)


def test_excel_serial_numbers_are_dates():
    assert parse_date(46082) == date(2026, 3, 1)
    assert parse_date(46082.0) == date(2026, 3, 1)


def test_ambiguous_dates_follow_the_configured_order():
    assert parse_date("03/04/2026", "dmy") == date(2026, 4, 3)
    assert parse_date("03/04/2026", "mdy") == date(2026, 3, 4)
    with pytest.raises(ValueError):
        parse_date("03/04/2026", "ymd")


def test_bad_dates_are_rejected():
    for bad in ["", "yesterday", "31/02/2026", "2026-13-01", "13/13/2026", 5, 1e9, "1/1/26"]:
        with pytest.raises(ParseError):
            parse_date(bad)


def test_periods():
    assert parse_period("3") == 3
    assert parse_period(3) == 3
    assert parse_period(3.0) == 3
    assert parse_period(" 12 ") == 12
    for bad in ["", "0", "17", "-1", "x", "3.5", 3.5]:
        with pytest.raises(ParseError):
            parse_period(bad)


def test_cell_text_keeps_information():
    assert cell_text(None) == ""
    assert cell_text(float("nan")) == ""
    assert cell_text(1001.0) == "1001"
    assert cell_text(1001) == "1001"
    assert cell_text(2.5) == "2.5"
    assert cell_text("  keep  ") == "  keep  "
    assert cell_text(date(2026, 3, 1)) == "2026-03-01"
    assert cell_text(datetime(2026, 3, 1, 4, 5)) == "2026-03-01 04:05:00"
