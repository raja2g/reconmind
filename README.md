# ReconMind AI

Explainable financial reconciliation for SAP FBL3N-style lease postings.

- A **Python rule engine** decides matches and clears exact ones.
- An **AI agent** (LangGraph) classifies each remaining exception (E01 to E10 or UNDETERMINED), cites policy text and evidence, and raises flags.
- A **finance SME** approves, rejects or asks for more information. Only an approval clears lines.
- Every decision and model call is stored in an append-only audit trail.

Capstone project, IIT Patna: Generative AI and Agentic AI for Developers. **Synthetic data only.**

---

## 1. Requirements

| Item | Version |
|---|---|
| Python | 3.11 |
| Git | any recent version |
| OS | Windows 10/11 (PowerShell) tested; Linux and macOS should work with the activation command changed |
| Network | needed once for `pip install`; the demo itself runs offline in mock mode |

No API key is needed to run the tests or the mock demo.

## 2. Installation

```powershell
git clone https://github.com/raja2g/reconmind.git
cd reconmind
python -m venv .venv
.\.venv\Scripts\Activate.ps1          # Linux/macOS: source .venv/bin/activate
pip install -r requirements.txt
pip install -e .
```

<<<<<<< HEAD
`pip install -e .` installs the `reconmind` package from `src/`. Without it every script fails with `ModuleNotFoundError: No module named 'reconmind'`.

If PowerShell refuses to run the activation script: `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`.

## 3. Configuration

The application runs without a `.env` file (defaults: mock model, local MCP). Create `.env` in the repository root only if you need to change something. Put each setting on its own line as `NAME=value`, with no quotes and no comment on the same line. Never commit `.env`.

| Variable | Meaning |
|---|---|
| `MCP_MODE` | `local` (default, runs the policy tools in-process), `remote` (uses the hosted server), or `auto` (remote with fallback to local) |
| `MCP_URL`, `MCP_TOKEN` | Required when `MCP_MODE=remote`: the server URL ending in `/mcp` and the shared token |
| `DB_PATH` | Optional: location of the SQLite database (default `data/reconmind.db`) |
| `MCP_SERVER_URL`, `MCP_AUTH_TOKEN` | Used by `scripts/mcp_remote_check.py`, and `MCP_AUTH_TOKEN` also by the hosted server (at least 16 characters) |
| `MCP_ALLOWED_HOSTS` | Hosted server only: its host name, without `https://` |

For the settings of the live language model (provider, key, model, budget), see `.env.example` and `config/params.yaml`. Live runs cost money; the app has a hard budget guard.

**Corporate networks:** a web filter may block the hosted server (`*.up.railway.app`). Use `MCP_MODE=local` there.

## 4. Run the demo

All commands from the repository root with the virtual environment active.

```powershell
python scripts/seed_config.py --reset
python scripts/import_file.py data/samples/sample_01_transactions.csv
python scripts/reconcile.py
python scripts/review_cli.py analyse-new
streamlit run app.py
```

Expected after `reconcile.py`: **57 lines considered, 23 rows cleared, 15 exceptions created.**

Warning: `--reset` deletes the database, including the cost ledger. Running `reconcile.py` a second time is safe: it reports 15 exceptions unchanged.

The Streamlit app has five screens: import and dashboard, exception queue, exception detail and decision, audit trail, evaluation and cost. A step-by-step script is in [docs/demo_script.md](docs/demo_script.md).

Command-line alternative: `python scripts/review_cli.py --help`.

## 5. Sample data for testing

| File | Purpose |
|---|---|
| `data/samples/sample_01_transactions.csv` | Main demo file: 65 rows, 26 scenarios |
| `data/samples/sample_01_transactions.xlsx` | Excel file for testing the Excel import path |
| `data/samples/sample_02_repeat_import.csv` | Repeat-import test: rows already imported must be recognised, not duplicated |
| `data/samples/sample_03_followup.csv` | Follow-up import: new and changed lines after the first run |
| `data/samples/expected_outcomes.json` | What the generator expects for each scenario |
| `data/golden/golden_set.json` | 10 hand-written hard cases with owner-approved answers |

Regenerate the samples (same seed gives identical files): `python scripts/generate_sample_data.py`. A test checks that the committed samples match the generator. The scenarios are described in [docs/sample_data_scenarios.md](docs/sample_data_scenarios.md).

To try your own file, use the same columns as `sample_01_transactions.csv` (CSV or Excel) and run `python scripts/import_file.py <your file>`.

## 6. Tests

```powershell
pytest
```

Expected: **570 passed** (about one minute). Tests use the mock model and need no network or key.

Fresh-clone check (clones the committed repository into a temp folder and runs install, seed, import, reconcile and pytest): `python scripts/clean_clone_test.py`.

## 7. Evaluation

```powershell
python scripts/run_eval.py          # see --help; live runs cost money
python scripts/make_report.py       # writes docs/evaluation_report.md
python scripts/check_guard_fp.py    # guard flags against correct and wrong answers
```

Results, model card and failure analysis: [docs/evaluation_report.md](docs/evaluation_report.md), [docs/model_card.md](docs/model_card.md), [docs/failure_analysis.md](docs/failure_analysis.md). The demo deck is `docs/ReconMind_AI_Demo.pptx`.

## 8. Architecture

See [docs/architecture.md](docs/architecture.md) (diagram).

```
CSV/Excel -> validate -> SQLite -> rule engine -> exceptions
exceptions -> agent (load, policy, investigate, classify, verify netting, validate, route)
agent <-> MCP server (policy knowledge base, category catalog, netting check)
agent <-> language model (budget guard)  ->  SME review  ->  audit trail
```

Repository layout:

| Path | Content |
|---|---|
| `src/reconmind/` | Application package (database, ingest, rules, AI agent, MCP, settings) |
| `scripts/` | Command-line entry points listed above |
| `tests/` | Automated tests |
| `config/` | Matrix, document types, currencies, parameters, category catalog, model prices |
| `data/samples/`, `data/golden/`, `data/eval/` | Sample files, golden cases, saved evaluation runs |
| `docs/` | Architecture, demo script, evaluation report, model card, failure analysis, decisions |
| `app.py` | Streamlit application |

## 9. Safeguards

- The agent never writes to the ledger; an SME decision is always required.
- Approving an E01 re-checks in Python that the lines are open, in one currency and net to exactly zero.
- Flags (low confidence, contradicting evidence, category not supported by the line roles, and others) and a triage score guide the reviewer.
- Text inside postings is data, not instructions; only the `sme_instruction` field is an instruction.
- Budget guard on every model call; each call is stored with its prompt version and cost.

## 10. Limitations

- Synthetic data and a small case set; one model and one prompt family.
- The current prompt (v2.0) was tuned on the evaluation cases. There is no holdout set, so 12/12 and 15/15 are development-set results.
- Model confidence is not calibrated (wrong answers came with 0.88 to 0.96).
- "Baseline" accuracy means agreement with the rule engine's hint, not independent truth.
=======
## Limits
- Synthetic data only.
- The AI never clears or writes to the ledger; every AI-classified exception needs an SME decision.
- Model confidence is not calibrated: wrong answers came with 0.88 to 0.96.
- Prompt v2.0 results are on the development set, not evidence of generalisation. There is no holdout set.
- The reviewer name identifies a user; it does not authenticate them.
- Remote MCP server verified on 15 Dec 2026 (health, auth, tool list). The app runs in local mode by default.
>>>>>>> 346d9c89e61c06e65efa775ed88f6f6693e81fb2
- The catalog has no category for "nets to zero but too many documents".
- The reviewer name identifies a user; it does not authenticate them.

## 11. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| `No module named 'reconmind'` | Run `pip install -e .` |
| `No module named pytest` | Run `pip install -r requirements.txt` again (pytest is listed) |
| `Invalid settings: MCP_URL is required when MCP_MODE=remote` | Set `MCP_MODE=local`, or provide `MCP_URL` and `MCP_TOKEN` |
| `DLL load failed ... Application Control policy has blocked this file` | Windows blocked a compiled library (for example pandas). This is a machine setting (Smart App Control or a corporate policy), not a project defect |
| `test_committed_samples_are_up_to_date` fails | Line endings. The repository's `.gitattributes` keeps sample files as LF; re-clone or run `git add --renormalize .` |
| Remote check: 502 or 404 | The hosted service is not running; check the Railway deployment logs |
| Remote check: 401 | `MCP_AUTH_TOKEN` differs between `.env` and the server, or the server was not redeployed after changing it |
| Remote check blocked by "Not allowed" redirect | Company web filter; run from another network or use `MCP_MODE=local` |
| Reconcile reports 0 rows cleared | You ran it a second time on the same database; use `seed_config.py --reset` to start over |

## 12. Hosted MCP server (optional)

The same tool code can run as a hosted server (Railway, from the `Dockerfile`, dependencies in `requirements-mcp.txt`). The server refuses to start unless `MCP_AUTH_TOKEN` (at least 16 characters) is set. Check it with `python scripts/mcp_remote_check.py` (expects health 200, no token 401, tool list with token). Verified on 15 December 2026 from a network without a web filter.
