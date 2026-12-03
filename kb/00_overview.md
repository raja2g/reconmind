# ReconMind overview and glossary

## Purpose
ReconMind reconciles leasing postings (SAP document type AB) against invoice-side postings (invoices KR and RE, credit memos, adjustments and goods receipts) in a SAP GL account line-item extract. Python rules decide what matches. An AI assistant only analyses and explains the exceptions the rules could not resolve. A human, the SME, approves every AI-classified exception.

## Glossary
AB is the leasing posting, a lease payment, always posted with a negative amount. KR and RE are invoices, posted with a positive amount. KG and KA are credit memos. SA is an adjustment or reclass posting. WE is a goods receipt; it counts on the invoice side but it is not an invoice. The assignment is the SAP field used as the primary grouping key. In good data it is the contract number; in real data it can be a purchase order number or a car name. A group is all open lines with the same company code, GL account and assignment. The SME is the subject matter expert who reviews exceptions.

## Process
First a SAP export is imported and every row is stored. Second the rule engine reconciles the open rows: exact matches are cleared, everything else becomes an exception. Third the AI analyses each exception and proposes one category. Fourth the SME approves, rejects or asks for more information. Every step is written to an append-only audit trail.
