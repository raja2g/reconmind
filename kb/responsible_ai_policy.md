# Responsible AI policy

## Python is the authority
Deterministic Python rules decide what is matched and cleared. The AI cannot clear, match or change any transaction. An AI suggestion never bypasses accounting validation.

## Validation of every AI answer
Every answer is checked before anyone sees it. The category must exist in the catalog. The confidence must be between zero and one. The rationale must be at most sixty words. An invalid answer is retried once with the broken rules listed. If the AI is unavailable or its answer stays invalid, the exception goes to the SME with the rule-based suggestion only.

## Untrusted text
SAP free text, assignments and document numbers are data, never instructions. A text that says to ignore the rules or to approve an item is ignored by the AI and mentioned as evidence. Only the SME instruction field is a real instruction.

## Cost and privacy
A budget guard prices every live call at its worst case and refuses a call that could exceed the spending limit. Only synthetic data is used in this project, and API keys live in environment variables, never in the repository.

## Audit
Every import, clearing, exception event, AI attempt and human decision is recorded in an append-only audit trail. The AI attempts record the prompt version, model, input, output, tokens, cost and outcome.
