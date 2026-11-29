"""Deterministic reconciliation rules: the accounting authority of ReconMind AI.

Modules:
    money    exact conversion between decimal amounts and integer minor units
    model    plain data objects shared by the rules (Line, Unit, Match, GroupResult)
    scope    load the open, in-scope lines and group them by company, GL and assignment
    matcher  reversal pairs and exact 1:1 pairing (netting and cross-assignment: Day 6)

Nothing here calls an AI model. Python decides what matches; the AI only explains
exceptions and can never bypass these rules.
"""
