"""Identity of a transaction row across imports.

Purpose:
    Decide whether a row in today's file is "the same row" as one imported before. The
    fingerprint is a short hash of the fields that identify a SAP line item.

Concepts used (good interview topics):
    * Idempotency by identity: the same business row always gets the same fingerprint.
    * Hashing (SHA-256) to turn a long text into a short fixed-size key.
    * The occurrence counter: two truly identical lines inside one file (for example
      two 50.00 lines of one invoice) must stay distinct, so they get occurrence 1
      and 2.
    * Reason Code, Text and User are NOT part of the identity: SAP may later show the
      same item as cleared, or the text may be edited, and it is still the same item.

Finance example:
    Invoice 5100000001, type KR, assignment CTR-1001-001, 450.00 EUR, posted in 2026
    always hashes to the same value, whichever file it arrives in.

Used by:
    ``reconmind.ingest.store`` (storing) and, on Day 4, repeat detection.
"""

from __future__ import annotations

import hashlib
import logging
from collections import Counter
from collections.abc import Iterable

from reconmind.ingest.validate import ImportRow

logger = logging.getLogger(__name__)

HASH_LENGTH = 32  # hex characters kept from the SHA-256 digest


def fingerprint_basis(row: ImportRow) -> str:
    """Return the text that identifies a row (before hashing).

    Fields, in order: company, GL, document number, document type, posting year,
    assignment (trimmed, upper case), amount in minor units.

    Args:
        row: A validated row.

    Returns:
        The pipe-separated identity text.
    """
    return "|".join(
        [
            row.company_code,
            row.gl_account,
            row.document_number,
            row.document_type,
            str(row.posting_date.year),
            row.assignment,
            str(row.amount_minor),
        ]
    )


def hash_key(basis: str, occurrence: int) -> str:
    """Hash an identity text plus occurrence number into the stored fingerprint.

    Args:
        basis: Text from ``fingerprint_basis``.
        occurrence: 1 for the first identical line in a file, 2 for the second, and so on.

    Returns:
        A 32-character hexadecimal fingerprint.
    """
    digest = hashlib.sha256(f"{basis}|{occurrence}".encode()).hexdigest()
    return digest[:HASH_LENGTH]


def fingerprints_for(rows: Iterable[ImportRow]) -> list[tuple[str, int]]:
    """Compute (fingerprint, occurrence) for every row of one file, in order.

    Args:
        rows: Validated rows of a single file.

    Returns:
        One pair per row, in the same order.
    """
    seen: Counter[str] = Counter()
    result: list[tuple[str, int]] = []
    for row in rows:
        basis = fingerprint_basis(row)
        seen[basis] += 1
        result.append((hash_key(basis, seen[basis]), seen[basis]))
    return result
