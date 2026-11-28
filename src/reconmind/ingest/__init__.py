"""Ingestion layer: read a SAP export, validate every row, store it.

Modules:
    parsers      parse one cell: amounts, dates, periods, plain text
    readers      read a CSV or Excel file into raw rows (no interpretation)
    validate     turn raw rows into validated ``ImportRow`` objects, or errors
    fingerprint  identity of a row across imports
    store        write a validated file to the database in one transaction
"""
