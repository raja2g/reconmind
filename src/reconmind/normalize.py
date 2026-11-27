"""Small, pure functions that put SAP-style values into one canonical form.

Purpose:
    SAP exports are inconsistent: company code 4 may arrive as 4, "4" or "0004".
    If two modules each "clean" values their own way, matching silently fails.
    This module is the single place where cleaning rules live.

Concepts used:
    * Pure functions (no I/O, no state) are the easiest code to test.
    * Normalise at the boundary: clean once on the way in, compare safely after.

Finance example:
    Config says company "0004" and the file says 4. Without normalisation the row
    would be treated as out of scope and never reconciled.

Used by:
    ``reconmind.db.seed`` now; ingestion and the rule engine later.
"""

from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

COMPANY_CODE_WIDTH = 4


def normalize_company_code(value: object) -> str:
    """Return a company code as a 4-character string.

    All-digit codes are left-padded with zeros ("4" becomes "0004"). Other values
    are trimmed and upper-cased.

    Args:
        value: Raw company code from a file or config (number or text).

    Returns:
        The canonical company code.

    Raises:
        ValueError: If the value is empty.
    """
    text = str(value).strip()
    if not text:
        raise ValueError("company code must not be empty")
    return text.zfill(COMPANY_CODE_WIDTH) if text.isdigit() else text.upper()


def normalize_code(value: object) -> str:
    """Trim and upper-case a code such as a document type, role or currency.

    Args:
        value: Raw code.

    Returns:
        The canonical upper-case code.

    Raises:
        ValueError: If the value is empty.
    """
    text = str(value).strip().upper()
    if not text:
        raise ValueError("code must not be empty")
    return text


def normalize_gl_account(value: object) -> str:
    """Trim a GL account number and keep it as text.

    GL accounts stay text because leading zeros are meaningful and the value is
    never used in arithmetic.

    Args:
        value: Raw GL account.

    Returns:
        The trimmed account as a string.

    Raises:
        ValueError: If the value is empty.
    """
    text = str(value).strip()
    if not text:
        raise ValueError("GL account must not be empty")
    return text
