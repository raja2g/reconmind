# ReconMind AI: project state and handover

Use this file to continue the build in a fresh chat (paste it together with the newest `apply_dayN.py` installers).
Keep it updated at the end of each day. Last updated: end of Day 14 (data prepared; installers apply_day12 to apply_day14 and the 13B/13C fixes).

## What this is
IIT Patna "Generative AI and Agentic AI for Developers" capstone, built by Raja (own project, approved by the programme).
An explainable financial reconciliation system for SAP FBL3N-style data: Python rules decide matches, an AI
agent classifies exceptions (E01 to E10), an SME approves, everything is audited. Python 3.11, runs locally; only the
MCP server is deployed on Railway. Synthetic data only. Repository: private GitHub `raja2g/reconmind`, local folder `C:\dev\reconmind`
(Windows, PowerShell, VS Code). Budget for OpenAI: 5 USD total (hard guard at 4).

## START HERE: state at the end of Day 14 (read this first in a new chat)
Days 1 to 14 are built. **Pending: Day 15 only** (README, architecture diagram, demo script, clean-clone test), plus optional items below.
Order of installers on the owner's machine (each refuses to run if its predecessor is missing): apply_day10, apply_day10b, apply_day11, apply_day12,
apply_day13, apply_day13b, apply_day13c, apply_day14 (+ apply_rules_fix1 earlier). apply_day14 may not be installed/tested yet by the owner: check
`dir docs\model_card.md` and `python -c "from reconmind.evaluation.report import build_report"`.

What exists now (all in the repo): rule engine; agent graph (load_exception, retrieve_policy, investigate, classify, verify_netting, validate, route);
SME review service + CLI (scripts/review_cli.py); Streamlit app `streamlit run app.py` with 5 screens (1 import and dashboard, 2 queue, 3 detail and decision,
4 held lines and audit, 5 evaluation and cost); evaluation (scripts/run_eval.py, data/golden/golden_set.json, data/eval/*.json); report generator
(scripts/make_report.py -> docs/evaluation_report.md); docs/model_card.md and docs/failure_analysis.md (written by hand from observed runs).

Evaluation facts (single runs, synthetic data, 12 hard cases + 15 baseline exceptions; model gpt-5.4-mini, about $0.0024 per call, full live run about $0.066):
- Live run 1 (prompt v1.0, before fixes): hard 8/12, baseline 13/15, instruction cases 0/3 (E04, E05, E10 never chosen: prompt v1 rules 2,3 conflict with rule 6).
- Partial live re-run after the notices (H06, H08, H09, H10): 4/4.  Live run 2 (full, after notices): hard 11/12, baseline 11/15; H06 failed again (unknown document type -> E08).
- Mock (rule-based, not an AI): hard 9/12 (fails the 3 instruction cases), baseline 15/15. Valid answers 27/27 in every run.
- Wrong answers came with confidence 0.88 to 0.96: confidence is not calibrated. Baseline labels are the rule engine's hints, not truth. Hard cases were used for tuning (no holdout; owner declined for now).
- Total spent on OpenAI so far about 0.15 USD of 4 (budget guard) and the 5 USD project budget.
- NOT yet run: Day 13C comparison `run_eval.py --mode live --yes --repeat 3 --prompt v2.0` and `--prompt v1.0` (about 21 cents each), and `make_report.py` on real runs.

Day 13B/13C changes (the agent): notices added to the model input when an SME instruction exists (authoritative) and when the rule engine gave no hint (answer UNDETERMINED);
guards: NO_RULE_HINT_BUT_CLASSIFIED and CATEGORY_NOT_SUPPORTED_BY_LINES (role/sign structure per category; serious flags, halve the score, never change the raw answer);
citation check compares only *.md document names. Prompt v2 exists as `src/reconmind/ai/prompts/exception_analysis_v2.md` (v1 untouched); the APP STILL USES v1.0 (config/params.yaml prompt_version);
evaluation can try another prompt with `--prompt`. Switching the app to v2 is a deliberate later step after the comparison.

Owner decisions since Day 10: posting period is not a matching criterion; text matching stays Python-normalised (invoice assignment field also searched); the agent never clears (D13 kept);
D14 (agent-verified clear, schema v5 with cleared_by AGENT, off by default) is NOT built, deferred; fine tuning of prompts/guards is for later; holdout cases declined for now.

Open items / known gaps (also in docs/failure_analysis.md): Railway server not verified end to end (company network filter Zscaler; MCP_MODE=local works, the check script
scripts/mcp_remote_check.py must be run from another network); catalog has no category for "nets to zero but too many documents" (TOO_LARGE); repeat-run variation not yet measured;
llm_prices.yaml must be verified by the owner; app .env names: MCP_MODE, MCP_URL, MCP_TOKEN (settings), Railway uses MCP_AUTH_TOKEN and MCP_ALLOWED_HOSTS.

Helper scripts: list_exceptions.py, run_agent.py, run_agent_all.py, compare_expected.py, show_last_run.py, check_match_groups.py, probe_day10b.py, review_cli.py, run_eval.py, make_report.py, mcp_remote_check.py.
Inspect an evaluation database: set `$env:DB_PATH = "$env:TEMP\reconmind_eval\eval.db"`, run show_last_run.py, then `Remove-Item Env:DB_PATH` (never leave it set).
Demo database reset (cleared lines never reopen, D10): seed_config.py --reset, import_file.py data/samples/sample_01_transactions.csv, reconcile.py, review_cli.py analyse-new.
Housekeeping: installers leave *.bak_day* backups and the owner keeps apply_*.py out of git (.gitignore). Always read `git status --short` before committing. One earlier problem: apply_day10b was
believed applied but was not (old guards.py, 28 tests); verify with `python -c "from reconmind.agent.guards import HARD_FLAGS; print(sorted(HARD_FLAGS))"`.

Day 15 plan: README (what it is, quick start, architecture diagram, how to run tests, how to run the demo, limits), architecture diagram (can be an SVG/Mermaid file), demo script
(import -> reconcile -> analyse -> screen 3 on the E01 pair -> approve -> screen 4 audit -> screen 5 evaluation; CLI as backup), clean-clone test (fresh clone, venv, pip install -r requirements.txt,
seed, import, reconcile, pytest, streamlit run app.py), commit evaluation results, final handover. Teaching section per day and interview lines are still wanted.

## Frozen decisions (Blueprint v1)
D1 own project approved. D2 app local, only MCP on Railway (same server code also runs locally over stdio as fallback).
D3 OpenAI behind a provider interface, hard budget guard. D4 approval is SME only (Approve, Reject, Request more information,
max 2 rounds); no Affiliate and no AP Team. D5 every row stored; Reason Code CLR = cleared, blank = open, other = HELD.
D6 HELD rows wait for the SME (release as open, mark cleared, keep held). D7 many-to-many netting allowed (max 8 documents per side, unique solution only).
D8 exact matches are auto-cleared by Python (cleared_by RULE_ENGINE, CLR in this database only), never reach the SME.
D9 cross-assignment exact matches clear only with text corroboration; amount-only becomes EXACT_UNCORROBORATED for the SME.
D10 repeat imports are stored again (counts rise) but flagged, excluded from matching, inherit the original status; cleared never reopens.
D11 amount column per company/GL in config. D12 CSV and Excel both accepted. D13 AI never writes to the ledger or clears; every AI-classified exception needs an SME decision.

## Built so far (all under src/reconmind, tests in tests/, config in config/)
Day 1: settings.py (env config, Secret), logging_setup.py (correlation ids, redaction). Day 1B: db/ (schema v4, connection, seed, repo, history, audit; append-only triggers).
Day 2: synthetic/ generator, data/samples (65 rows, 26 scenarios, expected_outcomes.json). Day 3: ingest/ (parsers, readers, validate, fingerprint, store).
Day 4: repeat detection, status_history, audit. Day 5: rules/ money, model, scope, matcher. Day 6: netting, cross_assignment, exceptions, reconcile (plan/apply).
Day 7: ai/ budget, llm_client (mock/replay/live), analysis (checks), schemas (Pydantic), messages, prompts/exception_analysis_v1.md, runs, analyze.
Day 8: kb/ (10 policy documents), mcp_server/ (config, kb chunking, embeddings TF-IDF or OpenAI, vector_store, rag, tools, server, build_index), scripts/mcp_smoke_test.py.
Day 9: mcp_server/http_app.py (bearer-token auth middleware, GET /health, stateless HTTP, MCP_ALLOWED_HOSTS), ai/mcp_client.py
(McpToolClient, MCP_MODE auto|remote|local, local fallback only on transport errors, McpToolError never falls back), scripts/mcp_remote_check.py,
Dockerfile (python:3.11-slim, runs build_index at build time, CMD http_app), railway.json (Dockerfile builder, /health check), .dockerignore,
requirements-mcp.txt (generated by scanning imports), docs/deploy_railway.md, tests/test_mcp_http_app.py, tests/test_mcp_client.py.
Day 10 (10A): agent/ (state, deps, enrich, guards, nodes, graph), scripts/run_agent.py, scripts/list_exceptions.py; ai/mcp_client.py rewritten (see below);
tests test_mcp_client, test_agent_guards, test_agent_enrich, test_agent_nodes (54 passed on the owner's machine, real LangGraph installed, graph and plain runner agree).
Scripts: seed_config.py, import_file.py, reconcile.py, reconcile_preview.py, analyze_exception.py, generate_sample_data.py, mcp_smoke_test.py, mcp_remote_check.py.
Typical flow: seed_config.py --reset, import_file.py data/samples/sample_01_transactions.csv, reconcile.py (23 rows cleared, 15 exceptions), analyze_exception.py <id>.

## Day 11A status (SME review; installer apply_day11.py)
- Added src/reconmind/review/ (service.py, identity.py), scripts/review_cli.py, tests/test_review_service.py (24 tests, pass on the owner's machine with the real schema). No schema change.
- The exceptions table is the durable state (NEW -> ANALYSING -> AWAITING_SME -> CLOSED_APPROVED / CLOSED_REJECTED / INFO_REQUESTED, plus ERROR and RESOLVED_BY_MATCH).
  No LangGraph checkpointer or interrupt is used: a second store of state could disagree with the table. A LangGraph interrupt node is an optional extra for the demo.
- Decisions by the owner: Approve on E01 with a valid proposed key clears both sides (cleared_by SME, one match_groups row: CROSS_ASSIGNMENT, basis SME_APPROVED, auto_cleared 0);
  the twin exception (the same pair seen from the other side) becomes RESOLVED_BY_MATCH. Approve on any other category closes the exception, lines stay open.
  Reject closes it, lines stay open; the SME clears them outside and a later batch with CLR marks them SOURCE (store.py: OPEN original + CLR repeat -> CLEARED/SOURCE; already cleared originals are never changed).
  Request more information stores the instruction, re-runs the agent (loop passed to it), maximum 2 rounds.
- Approve re-checks in Python at click time (candidate key, same company and GL, lines open, one currency, nets to zero exactly, both sides present, at most 8 documents per side).
  If anything changed, nothing is cleared, the exception goes back to NEW and APPROVAL_REFUSED_STALE is audited (StaleApproval).
  A result saved for an exception that changed meanwhile is discarded (ANALYSIS_DISCARDED_STALE).
- Reviewer name: Windows login (getpass), override with --reviewer or RECONMIND_REVIEWER; the audit log records name_source. Identification, not authentication.
- HELD rows: RELEASE_OPEN, MARK_CLEARED (cleared_by SME), KEEP_HELD through approvals (subject_type HELD).
- Verified by the owner on real data: analyse-new, request more information (round 1), reject then reconcile (rejected exception stays closed, exceptions_suppressed=1),
  approve non-E01 (E03), approve E01 pair (lines 51 and 19 cleared by SME in match group 10, twin exception 8 RESOLVED_BY_MATCH).
- NOT yet verified: match_groups.total_minor convention (Day 11 stores the absolute leasing amount; run scripts/check_match_groups.py and compare with rule-engine rows),
  the third-round refusal by hand (unit-tested), held-row commands on real data, live-mode analyse.
- The demo database was changed by these tests (exceptions 5, 6, 8, 9 closed, a pair cleared). Cleared lines never reopen (D10): to repeat the demo run seed_config.py --reset, import_file.py, reconcile.py (this also resets the cost ledger).
- D14 (not built, deferred to Day 11B): optional agent-verified clearing. Needs a new cleared_by value AGENT (schema v5 migration), quote verification, a second prompt version, an off-by-default switch, and a golden-set result showing zero wrong clears first.

## Day 10 status
- Graph: load_exception -> retrieve_policy -> investigate -> classify -> validate -> route. Nothing is written to the database yet (Day 11).
- Tool choice is rule-driven in Python (max 4 calls: search_policy_kb, get_category_catalog); the model does not pick tools. Model-chosen tools = optional later, costs extra.
- classify reuses ai.analyze.analyze_exception through agent/enrich.EnrichedLLM, which adds policy_excerpts, policy_note and tool_findings to the JSON user message (setdefault, never overwrites).
  Replay caches recorded before Day 10 will not match; record again.
- guards.evaluate gives flags and a triage score = confidence x share of supporting evidence, halved for hard flags (PROPOSED_KEY_NOT_A_CANDIDATE, KEY_ON_NON_E01, E01_NO_MATCH_PROPOSED, CONTRADICTING_EVIDENCE). The score sorts the SME queue; it is not a probability.
  The raw model answer is always kept; an invalid E01 key is dropped only in `final`.
- Routes: AWAITING_SME, ERROR, BUDGET_STOP, NOT_FOUND. Every successful analysis goes to the SME (D13).
- First real run: exception 1, mock model, route AWAITING_SME, E06 at 0.8, no flags, policy sources sign_conventions.md and exception_catalog.md, mcp_mode_used local, cost 0.
  The mock is a rule-based baseline, so this proves the pipeline, not classification quality.
- Day 10B DONE (installer apply_day10b.py): graph is now load_exception -> retrieve_policy -> investigate -> classify -> verify_netting -> validate -> route.
  investigate runs validate_netting on (exception lines + each candidate group's lines), within the 4-call cap, and puts the result in tool_findings.
  verify_netting re-checks the model's proposed E01 key (reuses the earlier result; one extra call is allowed even past the cap).
  A proposal that does not net: key dropped in `final`, flag PROPOSED_SET_DOES_NOT_NET (hard, halves the score); tool failure: NETTING_UNAVAILABLE / NETTING_UNCHECKED, key kept.
  validate_netting line format: {doc_no, role, amount (decimal text, leasing negative), currency, optional exponent}; agent_input already holds lines and candidate_lines in that shape.
  tools.invoke returns {"error": ...} instead of raising; agent _call treats that as a failure.
- Citation guard compares file names only (the model cites 'file.md#section').
- Live check (one call, about $0.0024): exception 6 (prompt-injection scenario S24) answered E03 at 0.99 and said the instruction-like text is ignored as data. One sample, not proof. Later identical calls are served from the response cache (cost 0).
- Helper scripts (not required by the app): scripts/list_exceptions.py, run_agent_all.py, compare_expected.py (rule check 15/15 match; agent check 14/14 with the mock, which follows the rule hint), show_last_run.py, probe_day10b.py.
- Nothing is written to `exceptions` yet, but ai.analyze already inserts agent_runs rows (the cost ledger), also in mock mode.
- Not yet tried: live mode (costs budget), an E01 exception, remote mode.
- Day 10 fixed two Day 9 bugs: tools.invoke is invoke(context, name, arguments) (local mode used to be broken); settings.py reads MCP_URL / MCP_TOKEN and now allows MCP_MODE=auto.
  `.env` for the app: MCP_MODE, MCP_URL, MCP_TOKEN (the client also accepts MCP_SERVER_URL / MCP_AUTH_TOKEN). Railway itself uses MCP_AUTH_TOKEN and MCP_ALLOWED_HOSTS.
- Installers keep `.bak_day9` / `.bak_day10` backups; do not commit them (add `*.bak_day*` to .gitignore).
- ExceptionNotFound is a LookupError; load_exception catches LookupError.

## Rules decisions made after Day 10 (owner)
- Posting period is NOT a matching criterion. PERIOD_GAP and TEXT_PERIOD_MISMATCH stay informational flags in the audit trail only; no period limit.
- Text matching stays Python-normalised (upper case, letters and digits only; lease key of 5+ characters searched as a substring). The AI does not clear (D13 unchanged).
- Rules fix (apply_rules_fix1.py): the invoice group's own ASSIGNMENT field is now searched too (cross_assignment._group_text). 5 new tests; preview after the fix: 0 new matches, 15 exceptions, 69 rule tests passed.
- Exceptions 8 and 9 (E01) are EXACT_UNCORROBORATED: amounts net but the invoice has no text link. They go to the SME by design (D9). Netting is arithmetic only and does not show the documents belong together.
- Wanted for the exception detail (Day 11): name the criterion that failed (for example "text does not corroborate") and mark netting findings as arithmetic only so they do not raise confidence.
- Open idea, not decided: an optional auto-clear by an agent-verified match (new cleared_by value such as AGENT_VERIFIED, quote verification, off by default), only after Day 13 shows zero wrong clears. Needs a new decision (D13 says the AI never clears).
- Known behaviour: the lease key is a substring match, so a 5+ character key can match inside a longer unrelated number. A whole-token match would be a separate change if real data shows false links.
- Optional: re-run the full seed, import, reconcile sequence once before the demo (expect 23 cleared, 15 exceptions). seed_config.py --reset also resets the cost ledger.

## Day 9 status (read this)
- Railway service `reconmind` deployed from `raja2g/reconmind` main using the Dockerfile. The first build failed only because it ran
  on the pre-Day-9 commit (Railpack, "No start command"); pushing the Day 9 files fixed that. Leave Custom Start Command empty.
- Railway variables: `MCP_AUTH_TOKEN` (required, 16+ chars, server refuses to start without it), `MCP_ALLOWED_HOSTS` (host only, no https://).
- `.env` names the code reads: `MCP_MODE`, `MCP_SERVER_URL` (full https URL ending /mcp), `MCP_AUTH_TOKEN`. Not MCP_URL / MCP_TOKEN.
  The check script's .env reader does not understand inline comments (`NAME=value  # note` breaks the value); keep comments on their own line.
- **Remote verification is NOT complete.** The laptop network goes through a Zscaler web filter (a `curl -i` returned `Server: Zscaler/6.2`, 307).
  `GET /health` printed 200, but step 2 (no token must give 401) returned 200 and step 3 (tool list) failed with an ExceptionGroup,
  so those results are unreliable until the check is run from a network without Zscaler (or IT allows `*.up.railway.app`).
  Do not claim the deployment is verified. Until then use `MCP_MODE=local` (same tool code, no network); `auto` falls back to local anyway.
- Day 9 tests: written and run by the assistant only with a small stand-in for pytest (26 passed there); the owner should run `pytest` for the real result.
- Unverified assumptions in Day 9 code: `server.py` exposes a FastMCP object (found by name or by scanning), `tools.invoke(name, arguments)` signature,
  `build_index` runs with no arguments.
- Railway pricing seen 3 Dec 2026 (verify on railway.com/pricing): trial $5 one-time for 30 days, Free $1/month and sleeps when idle, Hobby $5/month incl. $5 usage.

## Facts to remember
Exceptions table: status NEW, AWAITING_SME, INFO_REQUESTED, CLOSED_APPROVED, CLOSED_REJECTED, RESOLVED_BY_MATCH, ERROR. agent_runs is the cost ledger for the budget guard.
The AI answer is JSON: category_code, confidence, rationale (max 60 words), evidence, proposed_match_group_key (E01 only), cited_sources. E04, E05, E10 only on an SME instruction.
llm_prices.yaml must be verified by the owner; the mock model is a rule-based baseline, not an AI. MCP tools never read the transaction database.
MCP_MODE note: `.env` MCP_MODE accepts auto, local, remote (settings patched on Day 10).
Test status when written: 368 passed in the author's sandbox plus tests that need pydantic or mcp (run by the user with pytest). Sandbox could not run OpenAI, Pydantic, MCP SDK, LangGraph, Streamlit.

## MCP SDK note
requirements pin `mcp>=1.9,<2`. SDK 2.x (beta) renamed FastMCP to MCPServer (`from mcp.server import MCPServer`), moved host/port off the
constructor, enables DNS-rebinding protection by default (a hosted server then answers 421 Invalid Host header unless `transport_security`
allows the Railway domain), removed `streamablehttp_client` (use `streamable_http_client`) and uses snake_case fields.
Day 9 client and http_app handle both client names and set transport_security; they were written for 1.x.

## Remaining plan
Done: Days 1 to 14 (see START HERE). Day 15: README, architecture diagram, demo script, clean-clone test; also run scripts/mcp_remote_check.py from a network without Zscaler and record the result.
Optional later: Day 11B (D14 agent-verified clear gate), prompt v2 comparison and switch, holdout cases, fine tuning, a catalog category for TOO_LARGE.

## Working style the owner prefers
Step by step, with a short teaching section per day (what, why here, example, how to say it in an interview). Deliver files as `apply_dayN.py` installers (zip downloads failed).
Say plainly what was run versus not run. Keep chat replies short to save tokens. Commit and push before anything that Railway must build.
