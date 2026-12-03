# Exception catalog E01 to E10

## E01 Invalid/Unmatched assignment
Signals: same company and GL. One group has only a leasing line and another has only an invoice line with an equal and opposite amount, or the invoice text contains the leasing assignment. The assignment on the invoice is probably wrong. Expected comment: check the invoice assignment and correct it.

## E02 Unit price deviation between lease payment and invoice
Signals: leasing and invoice lines both exist on the assignment but the amounts differ. A repeating difference in history points to a price or indexation change. Expected comment: will report for indexation or change; check with the fleet management team and update.

## E03 Invoice posting is missing
Signals: a leasing line with no invoice-side line on the assignment, and no candidate group with a matching amount. Expected comment: invoice not received from the vendor, or the invoice is in the approval workflow.

## E04 Invoice posted for deactivated contracts
Signals: invoice posted for a deactivated contract. This cannot be detected from the data. Choose it only if the SME instruction says so. Expected comment: reclass to P&L.

## E05 Invoice posted for concluded contracts
Signals: invoice posted for a concluded contract. This cannot be detected from the data. Choose it only if the SME instruction says so. Expected comment: reclass to P&L, or extend or change the contract end date.

## E06 Invoice posted wrongly as Credit
Signals: an invoice-role document with a credit, negative, sign, where the absolute amount equals the leasing amount. Expected comment: check and correct the posting sign.

## E07 Credit note posted wrongly as Debit
Signals: a credit-role document with a debit, positive, sign, where the absolute amount equals a leasing or invoice amount. Expected comment: check and correct the posting sign.

## E08 Invoices posted but no lease entry found
Signals: invoice-side lines, which can be invoices, credit memos, adjustments or goods receipts, with no leasing AB document in the group and no candidate group that fits. The AB is missing. Expected comment: report for creation to the Leasing CoE.

## E09 Deviation due to reclass, correction or adjustment entry
Signals: reversal or adjustment postings: invoice-side documents that net to zero against each other, or adjustment-role documents such as SA. Usually posted as a correction. Expected comment: check and validate the correction entry.

## E10 Invoices prior to contract start date
Signals: invoice posted before the contract start date, an early invoice. This cannot be detected from the data. Choose it only if the SME instruction says so. Expected comment: reclass to P&L.
