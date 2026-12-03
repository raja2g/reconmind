"""Read a CSV or Excel file into raw rows, without interpreting any value.

Purpose:
    Get the cells of the file into Python exactly as they are. Meaning (is this an
    amount? a date?) is decided later in ``validate``, so reading stays simple and
    one bad cell never hides the others.

Concepts used (good interview topics):
    * Pandas as a file reader: ``read_csv`` with ``dtype=str`` and no NA conversion,
      so "   " stays "   " and "NA" is not turned into a missing value.
    * ``read_excel`` with ``dtype=object`` keeps real numbers and real dates as they
      are in the sheet, instead of guessing types.
    * Separation of concerns: reading knows about files; validation knows about
      finance.

Finance example:
    A Reason Code of three spaces means "open" in the business rules. If a reader
    stripped it to an empty string we would not notice the difference; if it turned
    "NA" into NaN we could silently lose a code.

Used by:
    ``reconmind.ingest.store``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

SUPPORTED_SUFFIXES = {".csv": "csv", ".xlsx": "xlsx"}
PREFERRED_SHEET = "Dump"
FIRST_DATA_ROW = 2  # row 1 holds the headers


class ReaderError(Exception):
    """Raised when a file cannot be opened or is not a supported format."""


@dataclass(frozen=True)
class RawTable:
    """The raw content of one file.

    Attributes:
        headers: Column names in file order, trimmed of surrounding spaces.
        rows: Pairs of (spreadsheet row number, mapping of header to raw cell value).
            Row numbers start at 2 because row 1 is the header.
        file_type: "csv" or "xlsx".
    """

    headers: list[str]
    rows: list[tuple[int, dict[str, Any]]]
    file_type: str


def file_type_of(path: Path) -> str:
    """Return "csv" or "xlsx" for a path.

    Args:
        path: File path.

    Returns:
        The file type.

    Raises:
        ReaderError: If the extension is not supported.
    """
    try:
        return SUPPORTED_SUFFIXES[path.suffix.lower()]
    except KeyError:
        raise ReaderError(
            f"Unsupported file type {path.suffix!r}; use one of {sorted(SUPPORTED_SUFFIXES)}"
        ) from None


def _to_table(frame: pd.DataFrame, file_type: str) -> RawTable:
    """Convert a DataFrame to a ``RawTable``."""
    headers = [str(column).strip() for column in frame.columns]
    frame.columns = headers
    records = frame.to_dict("records")
    rows = [(index + FIRST_DATA_ROW, record) for index, record in enumerate(records)]
    return RawTable(headers=headers, rows=rows, file_type=file_type)


def read_table(path: Path) -> RawTable:
    """Read a CSV or Excel file.

    For Excel, the sheet named "Dump" is used when present, otherwise the first sheet.

    Args:
        path: File to read.

    Returns:
        The raw table.

    Raises:
        ReaderError: If the file is missing, unsupported, empty or unreadable.
    """
    if not path.is_file():
        raise ReaderError(f"File not found: {path}")
    file_type = file_type_of(path)
    try:
        if file_type == "csv":
            frame = pd.read_csv(
                path, dtype=str, keep_default_na=False, na_filter=False, encoding="utf-8-sig"
            )
        else:
            with pd.ExcelFile(path, engine="openpyxl") as workbook:
                sheet = PREFERRED_SHEET if PREFERRED_SHEET in workbook.sheet_names else 0
                frame = pd.read_excel(workbook, sheet_name=sheet, dtype=object, na_filter=False)
    except pd.errors.EmptyDataError as error:
        raise ReaderError(f"File is empty: {path.name}") from error
    except Exception as error:  # corrupt zip, wrong encoding, locked file and so on
        raise ReaderError(f"Cannot read {path.name}: {error}") from error
    table = _to_table(frame, file_type)
    logger.info("Read %s: %d columns, %d data rows", path.name, len(table.headers), len(table.rows))
    return table
