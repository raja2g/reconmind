# Sign conventions and sign errors

## Normal signs
Leasing postings (AB) are negative. Invoices (KR, RE) are positive. Credit memos (KG, KA) are normally negative because they reduce what is owed. Goods receipts (WE) are positive. Adjustment postings (SA) can have either sign. The rule engine relies on these signs: a lease of minus 450.00 matches an invoice of plus 450.00.

## Invoice posted as credit (E06)
An invoice-role document with a negative sign, where its absolute amount equals the leasing amount, was posted as a credit by mistake. The rule engine reports AMOUNT_DIFF with the hint INVOICE_AS_CREDIT, because minus 520.00 and minus 520.00 do not net to zero. The suggested category is E06. This applies only when a leasing document exists in the group.

## Credit note posted as debit (E07)
A credit-role document with a positive sign, whose absolute amount equals a leasing or invoice amount, was posted as a debit by mistake. The rule engine reports the hint CREDIT_AS_DEBIT and suggests E07. This also applies only when a leasing document exists in the group, for example next to a pair that already matched.

## No lease in the group
If the group has no AB document at all, sign hints are not used. A negative invoice alone is reported as NO_LEASING_SIDE and the suggested category is E08, because the lease entry is missing.
