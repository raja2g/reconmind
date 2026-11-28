"""Write the synthetic sample files and the expected-outcomes label file.

Purpose:
    Turn the scenarios into the files you upload in the app (CSV and Excel) and a
    JSON file that says what a correct system must do with every row.

Concepts used (good interview topics):
    * Reproducibility: the same seed always gives the same CSV and labels.
    * Separation of data definition (scenarios), presentation (formats) and file
      writing (this module).
    * Ground truth for evaluation: ``expected_outcomes.json`` is what Day 3 to Day 6
      tests and the Day 13 evaluation compare against.
    * Repeat detection by fingerprint: the generator computes the expected import
      counters with the same row identity rule the importer will use.

Finance example:
    ``sample_02_repeat_import.csv`` is a byte-for-byte copy of sample 01. Importing it
    must raise the stored-row count, flag every row as a repeat and change nothing in
    the reconciliation.

Used by:
    ``scripts/generate_sample_data.py`` and the tests.
"""

from __future__ import annotations

import csv
import json
import logging
import random
import shutil
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

from openpyxl import Workbook

from reconmind.synthetic.formats import (
    choose_amount_style,
    choose_date_style,
    format_amount,
    format_date,
)
from reconmind.synthetic.scenarios import (
    CURRENCY_EXPONENT,
    IN_SCOPE_PAIRS,
    Dataset,
    SampleRow,
    build_dataset,
)

logger = logging.getLogger(__name__)

GENERATOR_VERSION = 1
DEFAULT_SEED = 42

COLUMNS = [
    "Company Code", "Account", "Document Number", "Document Type", "Posting Date",
    "Posting Period", "Assignment", "Text", "Amount in Local Currency",
    "Amount in Document Currency", "Currency", "Reason Code", "User Name",
]
FILE_CSV_01 = "sample_01_transactions.csv"
FILE_XLSX_01 = "sample_01_transactions.xlsx"
FILE_CSV_02 = "sample_02_repeat_import.csv"
FILE_CSV_03 = "sample_03_followup.csv"
FILE_JSON = "expected_outcomes.json"
FILE_MARKDOWN = "sample_data_scenarios.md"
_DATE_COLUMN = COLUMNS.index("Posting Date") + 1  # openpyxl columns start at 1


def classify_source(row: SampleRow) -> str:
    """Classify a row the way the importer must (scope first, then Reason Code).

    Args:
        row: A sample row.

    Returns:
        One of "out_of_scope", "open", "cleared", "held".
    """
    if (row.company_code, row.gl_account) not in IN_SCOPE_PAIRS:
        return "out_of_scope"
    code = row.reason_code.strip().upper()
    if code == "":
        return "open"
    return "cleared" if code == "CLR" else "held"


def row_keys(rows: list[SampleRow]) -> list[str]:
    """Return one identity key per row: fingerprint basis plus occurrence number.

    Identical lines inside one file get occurrence 1, 2, 3 so each stays distinct.

    Args:
        rows: Rows of one file.

    Returns:
        Keys in the same order as ``rows``.
    """
    seen: Counter[str] = Counter()
    keys = []
    for row in rows:
        basis = row.fingerprint_basis()
        seen[basis] += 1
        keys.append(f"{basis}|{seen[basis]}")
    return keys


def import_counts(rows: list[SampleRow], prior_keys: set[str]) -> dict[str, int]:
    """Compute the expected import counters of one file.

    Args:
        rows: Rows of the file.
        prior_keys: Row keys already stored by earlier imports.

    Returns:
        Counters: rows_read, rows_new, rows_repeat, source_open, source_cleared,
        source_held, out_of_scope. Status counters use the source classification.
    """
    keys = row_keys(rows)
    kinds = Counter(classify_source(r) for r in rows)
    repeats = sum(1 for k in keys if k in prior_keys)
    return {
        "rows_read": len(rows),
        "rows_new": len(rows) - repeats,
        "rows_repeat": repeats,
        "source_open": kinds["open"],
        "source_cleared": kinds["cleared"],
        "source_held": kinds["held"],
        "out_of_scope": kinds["out_of_scope"],
    }


def validate_dataset(dataset: Dataset) -> None:
    """Check the dataset obeys its own design rules.

    Args:
        dataset: The dataset to check.

    Raises:
        ValueError: If an out-of-scope row also carries a Reason Code, or a scenario
            has no expected outcome.
    """
    for row in dataset.rows_01 + dataset.rows_03:
        if classify_source(row) == "out_of_scope" and row.reason_code.strip():
            raise ValueError(f"Out-of-scope row {row.doc_no} must not have a Reason Code")
    for scenario in dataset.scenarios:
        if not scenario.outcomes:
            raise ValueError(f"Scenario {scenario.name} has no expected outcome")


def _csv_cells(row: SampleRow, rng: random.Random) -> list[str]:
    """Return the text cells of one CSV line."""
    d_style = choose_date_style(rng, row.posting_date, allow_excel=False)
    a_style = choose_amount_style(rng, row.amount, allow_number=False)
    return [
        row.company_code, row.gl_account, row.doc_no, row.doc_type,
        str(format_date(row.posting_date, d_style)), str(row.period), row.assignment, row.text,
        str(format_amount(row.local_amount, CURRENCY_EXPONENT[row.local_currency], a_style)),
        str(format_amount(row.amount, CURRENCY_EXPONENT[row.currency], a_style)),
        row.currency, row.reason_code, row.user_name,
    ]


def _xlsx_cells(row: SampleRow, rng: random.Random) -> list[Any]:
    """Return the cells of one Excel row (numbers, real dates and text mixed)."""
    d_style = choose_date_style(rng, row.posting_date, allow_excel=True)
    a_style = choose_amount_style(rng, row.amount, allow_number=True)
    return [
        int(row.company_code), int(row.gl_account), int(row.doc_no), row.doc_type,
        format_date(row.posting_date, d_style), row.period, row.assignment, row.text,
        format_amount(row.local_amount, CURRENCY_EXPONENT[row.local_currency], a_style),
        format_amount(row.amount, CURRENCY_EXPONENT[row.currency], a_style),
        row.currency, row.reason_code, row.user_name,
    ]


def _shuffled(rows: list[SampleRow], rng: random.Random) -> list[SampleRow]:
    """Return a shuffled copy so groups are not neatly adjacent, as in real dumps."""
    copy = list(rows)
    rng.shuffle(copy)
    return copy


def write_csv(path: Path, rows: list[SampleRow], seed: int, label: str) -> None:
    """Write rows to a CSV file with mixed date and amount styles.

    Args:
        path: Output file.
        rows: Rows to write (order is shuffled with the seed).
        seed: Seed for formatting and ordering.
        label: Name that separates this file's random stream from the others.
    """
    rng = random.Random(f"{seed}:{label}:csv")
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle, lineterminator="\n")
        writer.writerow(COLUMNS)
        for row in _shuffled(rows, rng):
            writer.writerow(_csv_cells(row, rng))
    logger.info("Wrote %s (%d rows)", path.name, len(rows))


def write_xlsx(path: Path, rows: list[SampleRow], seed: int, label: str) -> None:
    """Write rows to an Excel file with numeric cells, real dates and text.

    Args:
        path: Output file.
        rows: Rows to write (order is shuffled with the seed).
        seed: Seed for formatting and ordering.
        label: Name that separates this file's random stream from the others.
    """
    rng = random.Random(f"{seed}:{label}:xlsx")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Dump"
    sheet.append(COLUMNS)
    for row in _shuffled(rows, rng):
        sheet.append(_xlsx_cells(row, rng))
        date_cell = sheet.cell(row=sheet.max_row, column=_DATE_COLUMN)
        if not isinstance(date_cell.value, str):
            date_cell.number_format = "DD/MM/YYYY"
    workbook.properties.creator = "ReconMind synthetic data"
    workbook.properties.created = datetime(2026, 1, 1)
    workbook.properties.modified = datetime(2026, 1, 1)
    workbook.save(path)
    logger.info("Wrote %s (%d rows)", path.name, len(rows))


def _row_summary(row: SampleRow) -> dict[str, str]:
    """Return a readable summary of a row for the JSON labels."""
    return {"doc_no": row.doc_no, "doc_type": row.doc_type, "assignment": row.assignment,
            "amount": f"{row.amount:f}", "currency": row.currency,
            "reason_code": row.reason_code}


def build_expected(dataset: Dataset, seed: int) -> dict[str, Any]:
    """Assemble the contents of ``expected_outcomes.json``.

    Args:
        dataset: The dataset.
        seed: The seed used.

    Returns:
        A JSON-serialisable dictionary with file counters, scenarios and follow-ups.
    """
    keys_01 = set(row_keys(dataset.rows_01))
    counts_01_fresh = import_counts(dataset.rows_01, set())
    counts_01_again = import_counts(dataset.rows_01, keys_01)
    counts_03_fresh = import_counts(dataset.rows_03, set())
    counts_03_after = import_counts(dataset.rows_03, keys_01)
    files = {
        FILE_CSV_01: {"fresh_database": counts_01_fresh, "after_sample_01": counts_01_again},
        FILE_XLSX_01: {"fresh_database": counts_01_fresh, "after_sample_01": counts_01_again,
                       "note": "Same rows as the CSV, written with different cell types."},
        FILE_CSV_02: {"fresh_database": counts_01_fresh, "after_sample_01": counts_01_again,
                      "note": "Byte-for-byte copy of sample 01."},
        FILE_CSV_03: {"fresh_database": counts_03_fresh, "after_sample_01": counts_03_after},
    }
    return {
        "generator": {"name": "reconmind.synthetic", "version": GENERATOR_VERSION, "seed": seed},
        "row_identity": "company|gl|document number|document type|posting year|"
                        "ASSIGNMENT (trimmed, upper case)|amount in minor units of the "
                        "configured amount column|occurrence number inside the file",
        "classification_order": "scope (company and GL in the matrix), then Reason Code: "
                                "blank=open, CLR (any case, trimmed)=cleared, other=held",
        "files": files,
        "scenarios": [
            {"id": s.scenario_id, "name": s.name, "description": s.description,
             "company_code": s.company_code, "tags": list(s.tags),
             "rows": [_row_summary(r) for r in s.rows], "outcomes": s.outcomes}
            for s in dataset.scenarios
        ],
        "followup_outcomes": dataset.followups,
    }


def render_markdown(expected: dict[str, Any]) -> str:
    """Render the scenario list as a Markdown table for the docs folder.

    Args:
        expected: The dictionary from ``build_expected``.

    Returns:
        Markdown text.
    """
    lines = [
        "# Synthetic sample data scenarios",
        "",
        "Generated by `scripts/generate_sample_data.py`. Do not edit by hand.",
        "All data is invented.",
        "",
        "| Id | Scenario | Company | What it tests | Expected outcome |",
        "| --- | --- | --- | --- | --- |",
    ]
    for s in expected["scenarios"]:
        outcome = "; ".join(
            o["outcome"] + (f" {o['match_type']}" if "match_type" in o else "")
            + (f" {o['rule_reason']}/{o['suggested_category']}" if "rule_reason" in o else "")
            for o in s["outcomes"]
        )
        lines.append(f"| {s['id']} | {s['name']} | {s['company_code']} | "
                     f"{s['description']} | {outcome} |")
    lines += ["", "## Follow-up file (sample 03)", "", "| Scenario | Outcome | Note |",
              "| --- | --- | --- |"]
    for f in expected["followup_outcomes"]:
        lines.append(f"| {f['scenario']} | {f['outcome']} | {f['note']} |")
    lines.append("")
    return "\n".join(lines)


def generate_all(
    out_dir: Path, seed: int = DEFAULT_SEED, docs_dir: Path | None = None
) -> dict[str, Path]:
    """Generate every sample file.

    Args:
        out_dir: Folder for the CSV, XLSX and JSON files (created if missing).
        seed: Seed that makes the output reproducible.
        docs_dir: Optional folder for the Markdown scenario table.

    Returns:
        Mapping of file name to the path written.
    """
    dataset = build_dataset(seed)
    validate_dataset(dataset)
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = {name: out_dir / name
             for name in (FILE_CSV_01, FILE_XLSX_01, FILE_CSV_02, FILE_CSV_03, FILE_JSON)}

    write_csv(paths[FILE_CSV_01], dataset.rows_01, seed, "sample01")
    write_xlsx(paths[FILE_XLSX_01], dataset.rows_01, seed, "sample01")
    shutil.copyfile(paths[FILE_CSV_01], paths[FILE_CSV_02])
    logger.info("Copied %s to %s (identical bytes)", FILE_CSV_01, FILE_CSV_02)
    write_csv(paths[FILE_CSV_03], dataset.rows_03, seed, "sample03")

    expected = build_expected(dataset, seed)
    paths[FILE_JSON].write_text(
        json.dumps(expected, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    logger.info("Wrote %s", FILE_JSON)

    if docs_dir is not None:
        docs_dir.mkdir(parents=True, exist_ok=True)
        paths[FILE_MARKDOWN] = docs_dir / FILE_MARKDOWN
        paths[FILE_MARKDOWN].write_text(render_markdown(expected), encoding="utf-8")
        logger.info("Wrote %s", FILE_MARKDOWN)
    return paths
