# Failure analysis

Written from the evaluation runs and the inspected model calls of 13 December 2026. Exception numbers below belong to the
throwaway evaluation database (they differ from the demo database). The numbers per run are in `docs/evaluation_report.md`
(generated). Every claim here comes from a single run unless stated, on synthetic data and a small case set.

## How to trace any mismatch

| You want to see | Where |
|---|---|
| Expected against answered, with the model's reasoning | `docs/evaluation_report.md`, section 5 (generated from `data/eval/run_*.json`) |
| The same on screen | Streamlit screen 5, "Wrong or missing answers" |
| One case in detail (flags, evidence, rationale, netting) | Screen 3 for a real exception; for an evaluation run see the report |
| The exact model input and output of a call | `agent_runs` table; `python scripts/show_last_run.py <exception id> --input` (set `DB_PATH` to the database that holds it) |
| Who decided what | Screen 4, audit trail; `audit_events`, `approvals`, `status_history` (append-only) |
| What the right answer was meant to be | `data/golden/golden_set.json` (hard cases); the rule engine's own hint for the baseline set |
| Which prompt produced an answer | `agent_runs.prompt_version`; prompt files in `src/reconmind/ai/prompts/` (never edited, only added) |

## Failure patterns

| # | What happened | Evidence | Cause (as far as we can tell) | What was done | Status |
|---|---|---|---|---|---|
| F1 | SME instructions ignored: E04, E05, E10 never chosen; the model answered E08 and wrote that it "followed the instruction". | First live run: H08, H09, H10 all E08. | Prompt v1 conflict: rules 2 and 3 (follow the instruction, E04/E05/E10 only on instruction) against rule 6 (no lease means E08), plus a strong rule hint. The instruction did reach the model. | Notice in the model input that the instruction is authoritative; prompt v2 states the order of authority. | Mitigated: correct in all 3 full runs on prompt v2.0 (also in two earlier runs). Same cases that were tuned on; not independent evidence.|
| F2 | Unknown document type or no rule hint: the model guessed a category instead of UNDETERMINED. | H06 (E08, then right, then E08 again); baseline exception with a ZZ document (E01 / E08). | The model treated an unknown role as an absent document. | Notice to answer UNDETERMINED; guard `NO_RULE_HINT_BUT_CLASSIFIED`; prompt v2 rule 3. | Guarded and, on prompt v2.0, correct in all 3 full runs (H06 and the ZZ document case). Development-set result; a holdout is needed. |
| F3 | Wrong category with high confidence and a self-contradicting rationale. | E03 for a group with only an invoice (0.94); E09 for nine invoices against one lease (0.96); E08 for a group with a lease line (0.88). | Model reasoning error; confidence is not calibrated. | Guard `CATEGORY_NOT_SUPPORTED_BY_LINES` checks roles and signs; prompt v2 lists the structure of each category. | Guarded by a flag, not prevented. Guard measured on the saved live runs (15 Dec 2026): it flagged 9 wrong-answer records and 0 correct answers. The 9 are records across runs, not distinct cases; small sample. |
| F4 | Disagreement with the rule engine that is defensible. | Credit memo alone: rule hint E07, model E08. | The catalog text for E07 needs a counterpart amount that is not in the group. | None. | Not a defect. The SME decides. Shows that the rule hint is not ground truth. |
| F5 | No category fits "documents net to zero but are too many to match automatically". | One lease against nine invoices (rule reason `TOO_LARGE`): rule hint E02, model E09. Neither fits. | Catalog gap. | Prompt v2 rule 7 (UNDETERMINED if the hint's structure does not hold). | Open: needs a catalog decision by the owner. |
| F6 | Replies with more than six citations failed validation. | Two calls needed a retry in one run. | Model over-citing; it also cited input fields instead of documents. | Citation check now compares document names only; prompt v2 asks for at most 4. | Mitigated. The retry worked and every answer was valid in each run. |
| F7 | Run-to-run variation. | H06 passed once and failed once; baseline 13 then 11 of 15 with no change affecting those cases. | Model sampling. | `run_eval.py --repeat N` and the variation table in the report. | Reduced on the development set: prompt v2.0 gave 12/12 and 15/15 in 3 of 3 runs, while v1.0 varied (11, 12, 11 and 12, 11, 11). Three runs are still too few to claim stability. Open. |
| F8 | The baseline labels are the rule engine's hints, not independent truth. | Section 1 of the report. | Design of the evaluation. | Stated in the report. | Open: a holdout set with owner-approved answers has not been written. |
| F9 | The remote MCP server on Railway was not verified end to end. | The company network filter intercepted the check. | Environment. | `MCP_MODE=local` runs the same tool code in-process; `auto` falls back. | Closed 15 Dec 2026: health 200, /mcp without a token 401, tool list with token OK, run from a personal network. The app also ran in remote mode there (570 tests passed). The company network still blocks the Railway host, so use MCP_MODE=local on the office laptop.|

## What the design already contains against these failures

- The agent never writes to the ledger. An SME decision is always required (a person clears, recorded as `cleared_by SME`).
- Approving an E01 re-checks in Python that the lines are still open, in one currency, and net to exactly zero; otherwise nothing is cleared.
- Flags tell the SME where to look; serious flags halve the triage score. The model's raw answer is always kept next to the checked one.
- Cost is limited by a budget guard and, for evaluation, a per-run cap that is verified before the run starts.

<!-- day15-update -->
## Update after Day 14 (17 saved runs, synthetic data, 12 hard and 15 baseline cases)

| Setting | Full runs | Hard (of 12) | Baseline (of 15) |
|---|---|---|---|
| Live, prompt v2.0 | 3 | 12 every run | 15 every run |
| Live, prompt v1.0 with code fixes | 3 | 11, 12, 11 | 12, 11, 11 |
| Mock (rule-based, not an AI) | 5 | 9 | 15 |

- One v1.0 run had 26 of 27 valid answers (a rationale had 61 words).
- CATEGORY_NOT_SUPPORTED_BY_LINES flagged 3 of the 5 wrong answers in the last v1.0 run.
- Across the saved live runs it flagged 0 correct answers (scripts/check_guard_fp.py, 15 Dec 2026); sample is small.
- Caveat: v2.0 rules were written after looking at these failures, so this is a
  development-set result. Baseline means agreement with the rule engine's hint, not truth.
