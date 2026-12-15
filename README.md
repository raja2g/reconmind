# ReconMind AI

Explainable financial reconciliation for SAP FBL3N-style data. Python rules decide matches,
an AI agent classifies the exceptions (E01 to E10), an SME approves, and decisions are audited.
Capstone project for IIT Patna "Generative AI and Agentic AI for Developers". Synthetic data only.

## Quick start (Windows PowerShell, Python 3.11)

    python -m venv .venv
    .\.venv\Scripts\Activate.ps1
    pip install -r requirements.txt
    python scripts/seed_config.py --reset
    python scripts/import_file.py data/samples/sample_01_transactions.csv
    python scripts/reconcile.py
    python scripts/review_cli.py analyse-new
    streamlit run app.py

Expected after reconcile: 23 rows cleared, 15 exceptions.
Warning: `--reset` also resets the cost ledger.

## Architecture
See [docs/architecture.md](docs/architecture.md).

## Tests and evaluation

    pytest
    python scripts/run_eval.py
    python scripts/make_report.py

Live model runs cost money. See [docs/evaluation_report.md](docs/evaluation_report.md),
[docs/model_card.md](docs/model_card.md) and [docs/failure_analysis.md](docs/failure_analysis.md).

## Demo
See [docs/demo_script.md](docs/demo_script.md).

## Limits
- Synthetic data only.
- The AI never clears or writes to the ledger; every AI-classified exception needs an SME decision.
- Model confidence is not calibrated: wrong answers came with 0.88 to 0.96.
- Prompt v2.0 results are on the development set, not evidence of generalisation. There is no holdout set.
- The reviewer name identifies a user; it does not authenticate them.
- Remote MCP server verified on 15 Dec 2026 (health, auth, tool list). The app runs in local mode by default.
- The catalog has no category for "nets to zero but too many documents".
