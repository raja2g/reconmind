"""Database layer: schema, connections, config seeding, history, audit and read helpers.

Modules:
    connection  open SQLite safely, create the schema, transaction helper
    seed        load the YAML configuration into the config tables
    repo        read helpers for configuration and transaction counts
    history     append-only status history of transactions
    audit       append-only audit events (UPDATE and DELETE are blocked by triggers)
"""
