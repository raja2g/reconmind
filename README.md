# ReconMind AI

Explainable multi-agent financial reconciliation with RAG and MCP (IIT Patna GenAI capstone).

Status: Day 6 done (netting, cross-assignment, auto-clear, exceptions). The full README is written at the end.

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

Importing a file again is allowed. Every row is stored again and the counts rise, but rows already
seen (same fingerprint) are flagged `is_repeat`, point to their original and are excluded from
reconciliation. A repeat inherits the original's status, so a cleared row never reopens; if SAP now
shows an open original as CLR, the original is cleared too. Held originals wait for the SME.
Every import writes status history rows and an audit event (UPDATE and DELETE on both tables are
blocked by database triggers). Set `duplicate_policy: treat_as_new` in `config/params.yaml` for a
demo that reconciles repeats again (it double-counts).

## Reconciling

    python scripts/reconcile_preview.py --verbose     dry run: what would happen
    python scripts/reconcile.py                       clear exact matches, raise exceptions

The rule engine works only on OPEN, non-repeat, in-scope rows, and never matches across a company,
GL account, assignment or currency (cross-assignment links stay inside company, GL and currency).
Order of work per group: reversal pairs and zero-sum documents are set aside, documents are paired 1:1
(closest period first), then leftovers are netted when exactly one combination of up to 8 documents per
side nets to zero (1:N, N:1, N:M). Equal-and-opposite postings under different assignments are cleared
only when the text supports the link; an amount-only match becomes an exception for the SME.

Exact matches are cleared with `cleared_by = RULE_ENGINE` (Reason Code CLR in this database only; SAP
is not changed). Everything else becomes an exception with a rule reason (NO_INVOICE_SIDE,
NO_LEASING_SIDE, AMOUNT_DIFF, MULTI_SOLUTION, TOO_LARGE, REVERSAL_OPEN, EXACT_UNCORROBORATED,
DOCTYPE_NOT_CONFIGURED, MIXED_CURRENCY_DOCUMENT) and a suggested category E01 to E09. Re-running on
unchanged data changes nothing; a changed group revises its exception, a resolved one closes it.
