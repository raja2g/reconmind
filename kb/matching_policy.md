# Matching policy

## Group key and scope
Matching happens inside one group: the same company code, the same GL account and the same assignment. Only company and GL pairs that are active in the configured matrix are reconciled. A match never crosses a company code, a GL account or a currency. Rows outside the matrix are stored but never matched.

## Exact amount rule
Amounts are compared exactly in minor units, with no tolerance. A leasing amount is negative and an invoice-side amount is positive, so a valid match requires that the leasing amounts plus the invoice-side amounts add up to exactly zero. A difference of one cent is not a match. The amount column used for matching is configured per company and GL scenario.

## Document units
The lines of one document are added up first. An invoice with a gross line and a VAT line is one document and is compared as one amount. Matching works on documents, not on single lines.

## Pairing order
First, invoice-side documents that cancel each other, such as an invoice and its credit memo, are set aside as a reversal pair. Second, each leasing document is paired one to one with an invoice-side document of exactly the opposite amount, preferring the closest posting period. Third, what is left over is netted.

## Netting of several documents
After one to one pairing, a set of leasing documents and a set of invoice documents can still net to zero together: one lease against two invoices, two leases against one invoice, or several against several. The engine searches combinations of up to eight documents per side. If exactly one combination nets to zero it is matched and cleared. If two or more different combinations would net to zero the exception is MULTI_SOLUTION and a person decides. If a side has more than eight documents and the totals net to zero the exception is TOO_LARGE.

## Informational flags
A gap between posting periods (PERIOD_GAP) or an invoice text that names another month (TEXT_PERIOD_MISMATCH) is recorded as an informational flag. It does not stop an exact match and does not create an exception.
