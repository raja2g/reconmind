# Demo script (about 8 minutes)

## Before the demo
Reset so that the E01 pair is open again (this also resets the cost ledger):

    python scripts/seed_config.py --reset
    python scripts/import_file.py data/samples/sample_01_transactions.csv
    python scripts/reconcile.py
    python scripts/review_cli.py analyse-new
    streamlit run app.py

## Steps
1. Screen 1: import and dashboard. Say: rules cleared 23 rows; 15 exceptions remain.
2. Screen 2: the queue. Say: the score sorts the work; it is not a probability.
3. Screen 3: open the E01 pair (exceptions 8 and 9 in earlier runs; check the IDs).
   Say: the amounts net, but nothing in the text links them, so a person decides.
4. Approve. Both sides clear and the twin becomes RESOLVED_BY_MATCH.
5. Screen 4: show the audit entry for that decision.
6. Screen 5: evaluation and cost. State the development-set caveat yourself.

## Backup
If Streamlit fails, use `python scripts/review_cli.py --help` and show the same flow in the terminal.
