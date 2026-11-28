"""Parse single cells from a SAP export: amounts, dates, periods and text.

Purpose:
    SAP exports are messy: amounts like "1,234.56", "1234.56" or "1,234.56-", dates as
    ISO text, "20/4/2026", "3/21/2026" or real Excel dates, numbers stored as text.
    These pure functions turn each cell into a clean Python value, or raise a clear
    ``ParseError``.

Concepts used (good interview topics):
    * Parse, don't trust: every external value is checked at the boundary.
    * ``Decimal`` for money. A float such as 0.1 cannot be represented exactly, which
      is unacceptable when the rule is "sums to exactly zero".
    * Strict rejection beats silent guessing: European amounts ("1.234,56") and amounts
      with more decimals than the currency allows are rejected, never rounded.
    * Pure functions with no I/O are trivial to unit-test.

Finance example:
    "1,250,000" in JPY (0 decimals) is accepted; "1250000.50" in JPY is rejected
    because yen has no minor unit, so the file is flagged instead of losing 0.50.

Used by:
    ``reconmind.ingest.validate``.
"""

from __future__ import annotations

import logging
import math
import numbers
import re
from datetime import date, datetime, timedelta
from decimal import Decimal

logger = logging.getLogger(__name__)

MIN_PERIOD = 1
MAX_PERIOD = 16  # SAP has 12 normal and up to 4 special periods
_EXCEL_EPOCH = date(1899, 12, 30)
_EXCEL_SERIAL_RANGE = (20_000, 80_000)  # roughly the years 1954 to 2119
_FLOAT_NOISE_DIGITS = 6

_UK_AMOUNT = re.compile(r"^(\d{1,3}(,\d{3})+|\d+)(\.\d+)?$")
_ISO_DATE = re.compile(r"^(\d{4})-(\d{2})-(\d{2})(?:[ T].*)?$")
_SLASH_DATE = re.compile(r"^(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{4})$")
_DATE_ORDERS = ("dmy", "mdy")


class ParseError(ValueError):
    """Raised when a cell cannot be parsed into the expected type."""


def cell_text(value: object) -> str:
    """Convert any cell value to text without losing information.

    Whole-number floats become integers ("1001.0" is not a company code), dates become
    ISO text and missing values become an empty string.

    Args:
        value: Raw cell value from CSV or Excel.

    Returns:
        The value as text (not trimmed).
    """
    if value is None:
        return ""
    if isinstance(value, bool):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat(sep=" ")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, numbers.Integral):
        return str(int(value))
    if isinstance(value, numbers.Real):
        number = float(value)
        if math.isnan(number):
            return ""
        return str(int(number)) if number.is_integer() else repr(number)
    return str(value)


def parse_amount(value: object, exponent: int) -> Decimal:
    """Parse an amount into a ``Decimal`` with exactly ``exponent`` decimal places.

    Accepted: numbers, "1,234.56", "1234.56", "-1,234.56", "1,234.56-" (SAP trailing
    minus). Rejected: empty values, European format, double signs, and values with
    more decimals than the currency allows.

    Args:
        value: Raw amount (text or number).
        exponent: Decimal places of the currency (2 for EUR, 0 for JPY).

    Returns:
        The amount quantized to the currency's decimals.

    Raises:
        ParseError: If the value is not a valid amount for this currency.
    """
    if isinstance(value, bool):
        raise ParseError(f"amount {value!r} is not a number")
    if isinstance(value, Decimal):
        number = value
    elif isinstance(value, numbers.Integral):
        number = Decimal(int(value))
    elif isinstance(value, numbers.Real):
        as_float = float(value)
        if math.isnan(as_float) or math.isinf(as_float):
            raise ParseError(f"amount {value!r} is not finite")
        # Excel stores binary floats; rounding away float noise keeps 1234.56 exact.
        number = Decimal(repr(round(as_float, _FLOAT_NOISE_DIGITS)))
    else:
        number = _parse_amount_text(str(value))
    if number.normalize().as_tuple().exponent < -exponent:  # type: ignore[operator]
        raise ParseError(f"amount {value!r} has more than {exponent} decimal places")
    return number.quantize(Decimal(1).scaleb(-exponent))


def _parse_amount_text(raw: str) -> Decimal:
    """Parse the text forms of an amount (see ``parse_amount``)."""
    text = raw.strip()
    if not text:
        raise ParseError("amount is empty")
    trailing = text.endswith("-")
    if trailing:
        text = text[:-1].strip()
    leading = text.startswith("-")
    if leading:
        text = text[1:].strip()
    elif text.startswith("+"):
        text = text[1:].strip()
    if trailing and leading:
        raise ParseError(f"amount {raw!r} has two minus signs")
    if not _UK_AMOUNT.match(text):
        raise ParseError(f"amount {raw!r} is not in UK number format (1,234.56)")
    number = Decimal(text.replace(",", ""))
    return -number if (trailing or leading) else number


def parse_date(value: object, date_order: str = "dmy") -> date:
    """Parse a posting date.

    Accepted: real dates, Excel serial numbers, ISO text (with an optional time), and
    d/m/yyyy or m/d/yyyy text with "/", "." or "-". A slash date is read unambiguously
    when one part is above 12; otherwise ``date_order`` decides.

    Args:
        value: Raw date (text, number or date object).
        date_order: "dmy" (day first, default) or "mdy" for ambiguous slash dates.

    Returns:
        The date.

    Raises:
        ParseError: If the value is not a real calendar date.
        ValueError: If ``date_order`` is not "dmy" or "mdy".
    """
    if date_order not in _DATE_ORDERS:
        raise ValueError(f"date_order must be one of {_DATE_ORDERS}, got {date_order!r}")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, numbers.Real) and not isinstance(value, bool):
        low, high = _EXCEL_SERIAL_RANGE
        if not low <= float(value) <= high:
            raise ParseError(f"number {value!r} is not a plausible Excel date")
        return _EXCEL_EPOCH + timedelta(days=int(value))
    text = str(value).strip()
    if not text:
        raise ParseError("date is empty")
    iso = _ISO_DATE.match(text)
    try:
        if iso:
            return date(int(iso.group(1)), int(iso.group(2)), int(iso.group(3)))
        slash = _SLASH_DATE.match(text)
        if not slash:
            raise ParseError(f"date {text!r} is not in a recognised format")
        first, second, year = (int(g) for g in slash.groups())
        if first > 12:
            day, month = first, second
        elif second > 12:
            month, day = first, second
        elif date_order == "mdy":
            month, day = first, second
        else:
            day, month = first, second
        return date(year, month, day)
    except ValueError as error:
        if isinstance(error, ParseError):
            raise
        raise ParseError(f"date {text!r} is not a real calendar date") from error


def parse_period(value: object) -> int:
    """Parse a posting period (1 to 16).

    Args:
        value: Raw period (text or number; "3", 3 and 3.0 are all accepted).

    Returns:
        The period as an integer.

    Raises:
        ParseError: If the value is not a whole number from 1 to 16.
    """
    text = cell_text(value).strip()
    if not text.isdigit():
        raise ParseError(f"posting period {value!r} is not a whole number")
    period = int(text)
    if not MIN_PERIOD <= period <= MAX_PERIOD:
        raise ParseError(f"posting period {period} is outside {MIN_PERIOD} to {MAX_PERIOD}")
    return period
