# ReconMind AI

Explainable multi-agent financial reconciliation with RAG and MCP (IIT Patna GenAI capstone).

Status: Day 8 done (knowledge base and MCP server, run locally). The full README is written at the end.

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

## The AI layer (analysing one exception)

    python scripts/analyze_exception.py 3                       # mock mode: free, no key
    python scripts/analyze_exception.py 3 --instruction "It is for a concluded contract (E05)"

`LLM_MODE` in `.env` chooses the engine: `mock` is a rule-based stand-in that follows the rule engine's
suggestion (no key, no cost, and the baseline the real model is compared with), `replay` answers only
from the cache of earlier live calls, `live` calls OpenAI and caches every answer.

Safety: a hard budget guard (`LLM_BUDGET_USD`) prices every live call at its worst case before sending it
and refuses it if the total could cross the limit; prices come from `config/llm_prices.yaml`, which you
must check against the provider's pricing page. Replies are cut out of stray text, checked against the
business rules (catalog codes, E04/E05/E10 only on an SME instruction, a rationale of at most 60 words)
and converted to a Pydantic object; an invalid reply is retried once with the broken rules listed. SAP
text is sent as data, and the system prompt tells the model never to obey instructions found in it.
Every attempt is written to `agent_runs` with tokens, cost, latency and outcome. The AI changes no data.

## Knowledge base and MCP server (limited RAG)

    python -m reconmind.mcp_server.build_index        # build data/kb_index.json from kb/*.md
    python scripts/mcp_smoke_test.py                  # start the server over stdio and call every tool

The server exposes three read-only tools through MCP: `search_policy_kb` (cited passages from the ten policy
documents in `kb/`, or "not found"), `get_category_catalog` (E01 to E10) and `validate_netting` (exact check
that a proposed set of documents nets to zero). The tools are plain functions in `reconmind/mcp_server/tools.py`;
`server.py` only registers them. `RAG_EMBEDDER=tfidf` (default) is offline and free; `RAG_EMBEDDER=openai` uses
an OpenAI embedding model (set `OPENAI_API_KEY`, then rebuild the index). Retrieval is vector search only, with
a similarity threshold: a question the documents do not cover returns found=false and the agent must say so.
