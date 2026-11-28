# ReconMind AI

Explainable multi-agent financial reconciliation with RAG and MCP (IIT Patna GenAI capstone).

Status: Day 3 done (ingestion, validation and storage). The full README is written at the end.

## Quick start

    python -m venv .venv
    source .venv/bin/activate          # Windows: .venv\Scripts\activate
    pip install -r requirements-dev.txt
    pip install -e .
    cp .env.example .env               # Windows: copy .env.example .env
    python -m reconmind                # startup check
    python scripts/seed_config.py      # create the database and load config/*.yaml
    python scripts/import_file.py data/samples/sample_01_transactions.csv
    pytest

Use `python scripts/seed_config.py --reset` to delete and rebuild the development database.

## Sample data (synthetic, committed to the repository)

All data is invented. No real company, vendor, employee or SAP data is used.

| File | Purpose |
| --- | --- |
| `data/samples/sample_01_transactions.csv` | 65 SAP-style rows covering 26 scenarios |
| `data/samples/sample_01_transactions.xlsx` | Same rows as Excel (numeric cells, real dates, text) |
| `data/samples/sample_02_repeat_import.csv` | Identical copy of sample 01, for the repeat-import demo |
| `data/samples/sample_03_followup.csv` | 8 repeated rows and 5 new rows (resolves and revises exceptions) |
| `data/samples/expected_outcomes.json` | The correct answer for every scenario and file |
| `docs/sample_data_scenarios.md` | Readable table of the scenarios |

Regenerate them (same seed, same files) with:

    python scripts/generate_sample_data.py

A test fails if the committed files drift from the generator.

## Importing a file

    python scripts/seed_config.py --reset
    python scripts/import_file.py data/samples/sample_01_transactions.csv

Every row is validated first; one bad row rejects the whole file and nothing is stored (a
REJECTED batch record keeps the error list). Rows are classified as OPEN (blank Reason Code),
CLEARED (CLR), HELD (any other code) or OUT_OF_SCOPE (company and GL not in the matrix).
Repeat detection arrives on Day 4, so import each sample file once and use `--reset` to start over.
