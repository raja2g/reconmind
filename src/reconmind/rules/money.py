"""Exact money arithmetic: decimal amounts and integer minor units.

Purpose:
    Money is stored and compared as an integer number of minor units (cents, or whole
    yen for JPY). These helpers convert to and from ``Decimal`` without ever rounding
    silently.

Concepts used (good interview topics):
    * Why not float: 0.1 + 0.2 is 0.30000000000000004 in binary floating point, so
      "does it sum to exactly zero?" would give wrong answers.
    * Minor units: 1,234.56 EUR is the integer 123456 (exponent 2); 5,000 JPY is the
      integer 5000 (exponent 0). Integers add and compare exactly.
    * Refuse instead of round: converting 10.005 EUR to minor units raises an error,
      because rounding an accounting amount hides a data problem.

Finance example:
    Lease -450.00 EUR is -45000 and the invoice 450.00 EUR is 45000. The pair matches
    because -45000 + 45000 == 0, an exact integer test.

Used by:
    ``reconmind.rules.matcher`` (display of amounts) and later the UI and reports.
"""

from __future__ import annotations

import logging
from decimal import Decimal

logger = logging.getLogger(__name__)


def minor_to_decimal(minor: int, exponent: int) -> Decimal:
    """Convert integer minor units to a ``Decimal`` with ``exponent`` decimal places.

    Args:
        minor: Amount in minor units (for example 123456).
        exponent: Decimal places of the currency (2 for EUR, 0 for JPY).

    Returns:
        The amount, for example ``Decimal("1234.56")``.
    """
    return Decimal(minor).scaleb(-exponent).quantize(Decimal(1).scaleb(-exponent))


def decimal_to_minor(amount: Decimal, exponent: int) -> int:
    """Convert a ``Decimal`` amount to integer minor units, exactly.

    Args:
        amount: Amount such as ``Decimal("1234.56")``.
        exponent: Decimal places of the currency.

    Returns:
        The amount in minor units.

    Raises:
        ValueError: If the amount has more decimals than the currency allows. It is
            never rounded.
    """
    scaled = amount.scaleb(exponent)
    if scaled != scaled.to_integral_value():
        raise ValueError(f"{amount} has more than {exponent} decimal places")
    return int(scaled)


def format_money(minor: int, exponent: int, currency: str = "") -> str:
    """Format minor units for display, for example "-1,234.56 EUR".

    Args:
        minor: Amount in minor units.
        exponent: Decimal places of the currency.
        currency: Optional currency code appended to the text.

    Returns:
        A human-readable amount.
    """
    text = format(minor_to_decimal(minor, exponent), ",f")
    return f"{text} {currency}".strip()
