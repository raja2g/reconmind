# Model card: ReconMind AI exception analysis

Status: capstone project (IIT Patna, Generative AI and Agentic AI for Developers). Synthetic data only. Numbers are in
`docs/evaluation_report.md`, which is generated from the saved runs; this card does not repeat them so they cannot go stale.

## What it is

An explainable reconciliation assistant for SAP FBL3N-style lease postings.

- **Rule engine (Python, deterministic):** decides matches (same assignment, netting up to 8 documents per side, cross-assignment by
  text link) and clears exact matches itself. Equal amounts without a text link are never cleared automatically.
- **Agent (LangGraph):** load exception, retrieve policy text, investigate with tools, classify, verify netting, validate, route.
  It classifies exceptions into E01 to E10 or UNDETERMINED and may propose a match for E01. It writes nothing to the ledger.
- **Language model:** OpenAI `gpt-5.4-mini` through a provider interface, with a budget guard. A `mock` model (rule-based baseline,
  not an AI) and a `replay` mode exist for tests and free runs.
- **Policy lookup:** an MCP server over 10 policy documents (TF-IDF retrieval by default), run locally or on Railway.
- **Human:** an SME approves, rejects, or asks for more information (at most 2 rounds). Only an approval clears lines.

## Intended use

Decision support for a finance SME who reviews unmatched lease postings. Not for autonomous posting or clearing, not for real
data without a privacy review, not for other ledgers or languages.

## Safeguards

- Nothing is cleared by the agent (decision D13). Approving an E01 clears both sides as `cleared_by SME` after a Python re-check.
- Guards flag: low confidence, contradicting evidence, a proposed match that is not a candidate or does not net to zero, a
  category chosen when the rules had no hint, a category whose structure does not fit the line roles, citations of documents
  that were not retrieved.
- Only the `sme_instruction` field is an instruction. Text inside postings is data; injection texts in the evaluation did not
  change the category in the runs we saw (one single-sample observation, not a guarantee).
- Append-only audit log, status history and decision records; every model call stored with its prompt version and cost.
- Budget: hard guard in the app; each evaluation run has its own verified cap.

## Data

Synthetic. A generated sample file (65 rows, 26 scenarios) and 10 hand-written hard cases (12 lines) with owner-approved answers.
No personal or real company data.

## Evaluation

Two sets: the *hard cases* (the answer is not the rule engine's hint) and the *baseline* (the sample exceptions; the expected
answer is the rule engine's own hint). Results per run, variation across runs, per-case answers with the model's reasoning, and
cost are in `docs/evaluation_report.md`. Failure patterns and how to trace them are in `docs/failure_analysis.md`.

## Known limitations

- Small case set, one model, one prompt family. Differences of a case or two are noise (the same case passed and failed in
  different runs).
- The hard cases were used to tune the instruction and no-hint handling, so they are not an independent test of that behaviour.
  A holdout set has not been written.
- The model's confidence is not calibrated: wrong answers came with 0.88 to 0.96. Use the flags and the triage score.
- E04, E05 and E10 cannot be detected from the data and need an SME instruction by design.
- The catalog has no category for "nets to zero but too many documents to match automatically".
- The baseline labels are the rule engine's hints, not independent truth.
- Prices in `config/llm_prices.yaml` must be verified by the owner; observed cost was about $0.0024 per exception.
- The hosted MCP server was verified on 15 Dec 2026 from a personal network (health 200, /mcp without a token 401, tool list with token OK). The company network blocks the host, so the office laptop uses `MCP_MODE=local`; the same code runs in both modes.

## Risks

A wrong clear is irreversible (cleared lines never reopen). Mitigations: SME decision, Python re-check at click time, flags.
If real postings were used, line texts may contain personal data that would be sent to the model provider.

## Versioning

Prompts are files that are only added (`exception_analysis_v1.md`, `exception_analysis_v2.md`); the version is stored with each call.
The app uses v2.0 since decision D15 (15 Dec 2026); v1.0 stays available for rollback by setting `prompt_version`. Evaluation can try another prompt with `--prompt`. v2.0 is a development-set result with no holdout.

<!-- day15-update -->
## Update after Day 14 (saved runs, synthetic data, 12 hard and 15 baseline cases)

| Setting | Full runs | Hard (of 12) | Baseline (of 15) |
|---|---|---|---|
| Live, prompt v2.0 | 3 | 12 every run | 15 every run |
| Live, prompt v1.0 with code fixes | 3 | 11, 12, 11 | 12, 11, 11 |
| Mock (rule-based, not an AI) | 5 | 9 | 15 |

- One v1.0 run had 26 of 27 valid answers (a rationale had 61 words).
- CATEGORY_NOT_SUPPORTED_BY_LINES flagged 3 of the 5 wrong answers in the last v1.0 run.
  Across the saved live runs it flagged 0 correct answers (scripts/check_guard_fp.py, 15 Dec 2026); the sample is small and the cases were used for tuning.
- Caveat: v2.0 rules were written after looking at these failures, so this is a
  development-set result. Baseline means agreement with the rule engine's hint, not truth.
