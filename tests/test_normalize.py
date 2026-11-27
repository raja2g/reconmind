"""Tests for reconmind.normalize."""

import pytest

from reconmind.normalize import normalize_code, normalize_company_code, normalize_gl_account


def test_company_code_is_padded_to_four_digits():
    assert normalize_company_code(4) == "0004"
    assert normalize_company_code("4") == "0004"
    assert normalize_company_code(" 1001 ") == "1001"


def test_non_numeric_company_code_is_uppercased():
    assert normalize_company_code("ab1") == "AB1"


def test_codes_are_trimmed_and_uppercased():
    assert normalize_code(" eur ") == "EUR"


def test_gl_account_keeps_leading_zeros():
    assert normalize_gl_account(" 0026001000 ") == "0026001000"


def test_empty_values_are_rejected():
    for fn in (normalize_company_code, normalize_code, normalize_gl_account):
        with pytest.raises(ValueError):
            fn("  ")
