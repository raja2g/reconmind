# ReconMind AI: project state and handover

Use this file to continue the build in a fresh chat (paste it together with the newest `apply_dayN.py` installers).
Keep it updated at the end of each day.

## What this is
IIT Patna "Generative AI and Agentic AI for Developers" capstone, built by Raja (own project, approved by the programme).
An explainable financial reconciliation system for SAP FBL3N-style data: Python rules decide matches, an AI
agent classifies exceptions (E01 to E10), an SME approves, everything is audited. Python 3.11, runs locally; only the
MCP server is deployed on Railway. Synthetic data only. Repository: private GitHub `raja2g/reconmind`, local folder `C:\dev\reconmind`
(Windows, PowerShell, VS Code). Budget for OpenAI: 5 USD total (hard guard at 4).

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
Scripts: seed_config.py, import_file.py, reconcile.py, reconcile_preview.py, analyze_exception.py, generate_sample_data.py, mcp_smoke_test.py.
Typical flow: seed_config.py --reset, import_file.py data/samples/sample_01_transactions.csv, reconcile.py (23 rows cleared, 15 exceptions), analyze_exception.py <id>.

## Facts to remember
Exceptions table: status NEW, AWAITING_SME, INFO_REQUESTED, CLOSED_APPROVED, CLOSED_REJECTED, RESOLVED_BY_MATCH, ERROR. agent_runs is the cost ledger for the budget guard.
The AI answer is JSON: category_code, confidence, rationale (max 60 words), evidence, proposed_match_group_key (E01 only), cited_sources. E04, E05, E10 only on an SME instruction.
llm_prices.yaml must be verified by the owner; the mock model is a rule-based baseline, not an AI. MCP tools never read the transaction database.
Test status when written: 368 passed in the author's sandbox plus tests that need pydantic or mcp (run by the user with pytest). Sandbox could not run OpenAI, Pydantic, MCP SDK, LangGraph, Streamlit.

## MCP SDK note
requirements pin `mcp>=1.9,<2`. SDK 2.x (beta) renamed FastMCP to MCPServer (`from mcp.server import MCPServer`), moved host/port off the
constructor, enables DNS-rebinding protection by default (a hosted server then answers 421 Invalid Host header unless `transport_security`
allows the Railway domain), removed `streamablehttp_client` (use `streamable_http_client`) and uses snake_case fields. Day 9 must handle these if 2.x is used.

## Remaining plan
Day 9: Dockerfile for the MCP server only, bearer-token auth, health route, deploy to Railway, `ai/mcp_client.py` with remote mode and local fallback (calls tools.invoke directly), MCP_MODE setting (check Railway pricing and the SDK's HTTP client name first).
Day 10: LangGraph agent: nodes load_exception, retrieve_policy, investigate (tool calling, max 4 calls), classify (structured output), validate (deterministic guards, validate_netting), route; local tools get_exception_detail, find_candidate_groups, get_match_history; evidence/final score.
Day 11: interrupt/resume with SQLite checkpointer, SME and HELD decisions, loop cap 2, stale-answer discard, audit. Day 12: Streamlit screens 1 to 4. Day 13: golden set evaluation, screen 5, cost within budget.
Day 14: failure analysis, model card, eval report. Day 15: README, architecture diagram, demo, clean-clone test.

## Working style the owner prefers
Step by step, with a short teaching section per day (what, why here, example, how to say it in an interview). Deliver files as `apply_dayN.py` installers (zip downloads failed).
Say plainly what was run versus not run. Keep chat replies short to save tokens.
