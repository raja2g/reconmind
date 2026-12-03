# Clearing policy and Reason Code

## Reason Code states
The SAP Reason Code field decides whether a row may be reconciled. CLR means the transaction is cleared. A blank or empty value means the transaction is open. Any other value is unexpected: the row is stored and marked HELD for validation. Spaces around the code are ignored and the check is not case sensitive.

## What cleared means
Cleared rows are stored but excluded from reconciliation and from AI investigation. A row can be cleared because the SAP file says CLR, or because the rule engine matched it exactly. The record says who cleared it: SOURCE, RULE_ENGINE or SME.

## Clearing in ReconMind and in SAP
When the rule engine clears an exact match it sets the status to cleared and records Reason Code CLR in the ReconMind database only. SAP itself is not changed. Clearing the documents in SAP and preparing a journal entry remain manual steps outside this system.

## Held rows
A row with an unexpected Reason Code stays held until the SME decides: release it as open, mark it cleared, or keep it held. Held rows never take part in matching. They are listed on a validation screen and never block an import.

## Out of scope rows
A row whose company code and GL account are not in the configured matrix is stored with the status OUT_OF_SCOPE. It is reported but never matched.
