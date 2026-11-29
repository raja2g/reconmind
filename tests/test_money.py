"""Tests for reconmind.rules.money."""

from decimal import Decimal

import pytest

from reconmind.rules.money import decimal_to_minor, format_money, minor_to_decimal


def test_floats_are_not_exact_but_minor_units_are():
    assert 0.1 + 0.2 != 0.3  # why floats are unsuitable for "sums to exactly zero"
    cents = decimal_to_minor(Decimal("0.10"), 2) + decimal_to_minor(Decimal("0.20"), 2)
    assert cents == decimal_to_minor(Decimal("0.30"), 2) == 30


def test_conversion_round_trips_for_each_exponent():
    for amount, exponent, minor in [
        (Decimal("1234.56"), 2, 123456),
        (Decimal("-450.00"), 2, -45000),
        (Decimal("1250000"), 0, 1250000),
        (Decimal("1.250"), 3, 1250),
        (Decimal("0"), 2, 0),
    ]:
        assert decimal_to_minor(amount, exponent) == minor
        assert minor_to_decimal(minor, exponent) == amount


def test_more_decimals_than_the_currency_is_refused_not_rounded():
    with pytest.raises(ValueError):
        decimal_to_minor(Decimal("10.005"), 2)
    with pytest.raises(ValueError):
        decimal_to_minor(Decimal("1250000.5"), 0)
    assert decimal_to_minor(Decimal("10.500"), 2) == 1050  # trailing zeros are harmless


def test_minor_to_decimal_keeps_the_currency_decimals():
    assert str(minor_to_decimal(5, 2)) == "0.05"
    assert str(minor_to_decimal(-100, 0)) == "-100"
    assert str(minor_to_decimal(1000, 3)) == "1.000"


def test_format_money():
    assert format_money(-123456, 2, "EUR") == "-1,234.56 EUR"
    assert format_money(1250000, 0, "JPY") == "1,250,000 JPY"
    assert format_money(5, 2) == "0.05"
