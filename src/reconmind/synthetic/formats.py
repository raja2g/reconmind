"""Messy date and amount formatting, like a real SAP export.

Purpose:
    Real files mix several date and number styles in one column. Writing the sample
    data the same messy way forces the importer (Day 3) to handle them.

Concepts used:
    * Pure formatting functions that take a random generator, so output is
      reproducible for a given seed.
    * ``Decimal`` formatting: ``format(value, ",f")`` adds thousands separators
      without ever converting money to float.
    * Defensive data design: slash dates are only used when the day is above 12, so
      the sample data is never ambiguous (31/08 can only be day 31).

Finance example:
    The same amount -1,234.56 can appear as "-1,234.56", "-1234.56", "1,234.56-"
    (SAP trailing minus) or as a real Excel number.

Used by:
    ``reconmind.synthetic.generator``.
"""

from __future__ import annotations

import logging
import random
from datetime import date
from decimal import Decimal

logger = logging.getLogger(__name__)

DATE_STYLES = ("iso", "dmy_slash", "mdy_slash", "excel")
AMOUNT_STYLES = ("uk", "plain", "trailing_minus", "number")

_DATE_WEIGHTS = (30, 25, 25, 20)
_AMOUNT_WEIGHTS = (40, 25, 10, 25)
_AMBIGUOUS_MAX_DAY = 12


def choose_date_style(rng: random.Random, posting_date: date, allow_excel: bool) -> str:
    """Pick a date style that cannot be misread.

    Args:
        rng: Seeded random generator.
        posting_date: The date that will be written.
        allow_excel: True for XLSX files, where a real date cell is possible.

    Returns:
        One of ``DATE_STYLES``. Slash styles are chosen only when the day is above 12.
    """
    options = [
        (style, weight)
        for style, weight in zip(DATE_STYLES, _DATE_WEIGHTS, strict=True)
        if (allow_excel or style != "excel")
        and (posting_date.day > _AMBIGUOUS_MAX_DAY or not style.endswith("_slash"))
    ]
    styles, weights = zip(*options, strict=True)
    return rng.choices(styles, weights=weights, k=1)[0]


def format_date(posting_date: date, style: str) -> str | date:
    """Format a date in the given style.

    Args:
        posting_date: Date to write.
        style: One of ``DATE_STYLES``.

    Returns:
        Text, or a ``date`` object for the "excel" style (the XLSX writer stores it
        as a real date cell).

    Raises:
        ValueError: If the style is unknown.
    """
    if style == "iso":
        return posting_date.isoformat()
    if style == "dmy_slash":
        return f"{posting_date.day}/{posting_date.month}/{posting_date.year}"
    if style == "mdy_slash":
        return f"{posting_date.month}/{posting_date.day}/{posting_date.year}"
    if style == "excel":
        return posting_date
    raise ValueError(f"Unknown date style: {style!r}")


def choose_amount_style(rng: random.Random, amount: Decimal, allow_number: bool) -> str:
    """Pick an amount style.

    Args:
        rng: Seeded random generator.
        amount: The amount that will be written (the trailing-minus style needs a
            negative value).
        allow_number: True for XLSX files, where a numeric cell is possible.

    Returns:
        One of ``AMOUNT_STYLES``.
    """
    options = [
        (style, weight)
        for style, weight in zip(AMOUNT_STYLES, _AMOUNT_WEIGHTS, strict=True)
        if (allow_number or style != "number") and (amount < 0 or style != "trailing_minus")
    ]
    styles, weights = zip(*options, strict=True)
    return rng.choices(styles, weights=weights, k=1)[0]


def format_amount(amount: Decimal, exponent: int, style: str) -> str | float:
    """Format an amount in the given style.

    Args:
        amount: Signed amount.
        exponent: Decimal places of the currency (2 for EUR, 0 for JPY).
        style: One of ``AMOUNT_STYLES``.

    Returns:
        Text such as "-1,234.56", "-1234.56" or "1,234.56-", or a float for the
        "number" style.

    Raises:
        ValueError: If the style is unknown.
    """
    value = amount.quantize(Decimal(1).scaleb(-exponent))
    negative = value < 0
    grouped = format(abs(value), ",f")
    plain = format(abs(value), "f")
    if style == "uk":
        return ("-" if negative else "") + grouped
    if style == "plain":
        return ("-" if negative else "") + plain
    if style == "trailing_minus":
        return grouped + ("-" if negative else "")
    if style == "number":
        return float(value)
    raise ValueError(f"Unknown amount style: {style!r}")
