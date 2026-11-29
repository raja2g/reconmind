"""Small shared helpers for the matching modules: periods and text normalisation.

Purpose:
    Keep the tiny pure functions that several matching modules need in one place, so
    ``matcher``, ``netting`` and ``cross_assignment`` do not import each other in a circle.

Concepts used:
    * Avoiding circular imports by moving shared helpers into a leaf module.
    * Text normalisation: upper case, letters and digits only, so "BMW X3", "bmwx3" and
      "BMW-X3" compare equal.

Finance example:
    A lease is posted under the assignment "BMW X3" while the invoice text says "BMWX3
    leasing April". After normalisation both contain BMWX3, which links them.

Used by:
    ``reconmind.rules.matcher``, ``reconmind.rules.netting`` and
    ``reconmind.rules.cross_assignment``.
"""

from __future__ import annotations

import logging
import re

logger = logging.getLogger(__name__)

_TEXT_PERIOD = re.compile(r"(20\d{2})[/\-]?(0[1-9]|1[0-2])")
_NON_ALNUM = re.compile(r"[^A-Z0-9]")
_MIN_KEY_LENGTH = 5
_MIN_TWO_WORD_KEY_LENGTH = 8


def text_period(text: str) -> int:
    """Find a posting month written in a text, for example "2026/03" or "202603".

    Args:
        text: Line text.

    Returns:
        Year and month as one number (202603), or 0 if the text names no month.
    """
    found = _TEXT_PERIOD.search(text)
    return int(found.group(1) + found.group(2)) if found else 0


def period_index(ym: int) -> int:
    """Turn year-and-period (202603) into a running number, so distances can be measured.

    Args:
        ym: Year and period as one number.

    Returns:
        A running period count (year * 12 + period).
    """
    return (ym // 100) * 12 + (ym % 100)


def normalise(text: str) -> str:
    """Upper-case a text and keep only letters and digits.

    Args:
        text: Any text.

    Returns:
        The normalised text.
    """
    return _NON_ALNUM.sub("", text.upper())


def text_keys(assignment: str) -> list[str]:
    """Return the normalised search keys for an assignment.

    The whole assignment is a key when it has at least 5 characters. For assignments of
    three or more words, the first two words are a second key (SAP often truncates long
    names, so only the start of the name is reliable).

    Args:
        assignment: Assignment value.

    Returns:
        Zero, one or two keys.
    """
    keys: list[str] = []
    full = normalise(assignment)
    if len(full) >= _MIN_KEY_LENGTH:
        keys.append(full)
    words = assignment.upper().split()
    if len(words) > 2:
        two = normalise(words[0] + words[1])
        if len(two) >= _MIN_TWO_WORD_KEY_LENGTH:
            keys.append(two)
    return keys
