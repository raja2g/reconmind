"""ReconMind AI: explainable multi-agent financial reconciliation (IIT Patna capstone).

Package layout, built step by step (see Blueprint v1):
    settings       configuration read from environment variables
    logging_setup  logging with correlation IDs and secret redaction
    normalize      canonical forms for company codes, GL accounts and codes
    db             SQLite schema, connections, config seeding, read helpers
    synthetic      synthetic SAP-style sample data with expected outcomes
    ingest         read, validate and store SAP exports (CSV and Excel)
    rules          deterministic reconciliation rules (matching; the accounting authority)
    ai             LLM client, budget guard, prompts and structured outputs
    mcp_server     MCP server: policy search (RAG), category catalog, netting check
    (later steps)  ingest, rules, ai, agent, approvals, evaluation, ui

This file holds no runtime logic, so it has no logger. It only exposes the version.
"""

__version__ = "0.1.0"
