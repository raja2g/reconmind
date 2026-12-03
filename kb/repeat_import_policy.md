# Repeat imports

## Every import is stored
Importing the same data again adds rows to the database and the stored counts rise. The system never refuses a file for being a repeat, and every import is recorded with the hash of the file.

## Repeat rows
A row that was imported before is recognised by its fingerprint: company, GL account, document number, document type, posting year, assignment and amount in minor units, plus a counter for identical lines inside one file. A repeat is stored again, flagged as a repeat and linked to its original. Repeat rows are excluded from reconciliation, so nothing is counted twice.

## Cleared rows never reopen
A repeat inherits the current status of its original. If a row was cleared by the rule engine, SAP may still show it as open in a later file, but the system keeps it cleared. If SAP now shows an open row as CLR, the original is cleared too. A held original stays held until the SME decides.

## Exceptions and later imports
An open exception whose group later matches is resolved automatically. An exception whose lines change is revised and analysed again. A closed exception that would reappear unchanged is suppressed.
