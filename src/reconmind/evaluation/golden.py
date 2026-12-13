"""The golden set: hard cases where the right answer is NOT simply the rule engine's hint.

The cases live in data/golden/golden_set.json. This module reads them, writes them as a SAP-style CSV (same header as the
sample file, so the normal import runs unchanged) and lists what the agent is expected to answer.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

SAP_HEADER = [
    "Company Code", "Account", "Document Number", "Document Type", "Posting Date", "Posting Period", "Assignment", "Text",
    "Amount in Local Currency", "Amount in Document Currency", "Currency", "Reason Code", "User Name",
]
USER_NAME = "EVAL"


def load_golden(path: Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def group_key(golden: dict[str, Any], assignment: str) -> str:
    return f"{golden['company_code']}|{golden['gl_account']}|{assignment}"


def golden_rows(golden: dict[str, Any]) -> list[dict[str, str]]:
    rows = []
    for case in golden["cases"]:
        for line in case["lines"]:
            rows.append({
                "Company Code": golden["company_code"], "Account": golden["gl_account"],
                "Document Number": line["doc"], "Document Type": line["type"], "Posting Date": line["date"],
                "Posting Period": str(int(line["date"][5:7])), "Assignment": line["assignment"], "Text": line["text"],
                "Amount in Local Currency": line["amount"], "Amount in Document Currency": line["amount"],
                "Currency": golden["currency"], "Reason Code": "", "User Name": USER_NAME,
            })
    return rows


def write_csv(golden: dict[str, Any], path: Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=SAP_HEADER)
        writer.writeheader()
        writer.writerows(golden_rows(golden))
    return path


def expected_entries(golden: dict[str, Any]) -> list[dict[str, Any]]:
    """One entry per exception the agent is expected to classify."""
    entries = []
    for case in golden["cases"]:
        for expected in case["expect"]:
            assignment = expected.get("proposes_assignment")
            entries.append({
                "case": case["id"], "tags": list(case["tags"]), "instruction": case.get("instruction", ""),
                "description": case["description"], "documents": list(expected["documents"]),
                "category": expected["category"],
                "group_key": group_key(golden, assignment) if assignment else None,
            })
    return entries
