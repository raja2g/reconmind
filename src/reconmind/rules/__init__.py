"""Deterministic reconciliation rules: the accounting authority of ReconMind AI.

Modules:
    money            exact conversion between decimal amounts and integer minor units
    model            plain data objects shared by the rules (Line, Unit, Match, GroupResult)
    scope            load the open, in-scope lines and group them by company, GL, assignment
    matcher_support  shared helpers: period arithmetic and text normalisation
    matcher          reversal pairs, exact 1:1 pairing, then netting
    netting          unique, bounded subset netting (1:N, N:1, N:M)
    cross_assignment links leasing and invoices booked under different assignments
    exceptions       classify leftovers into exception specifications (rule reason, E01-E09)
    reconcile        plan and apply a run: clear matches, create/revise/resolve exceptions

Nothing here calls an AI model. Python decides what matches; the AI only explains
exceptions and can never bypass these rules.
"""
