# ReconMind AI

Explainable multi-agent financial reconciliation with RAG and MCP (IIT Patna GenAI capstone).

Status: Day 1B done (database schema and config seeding). The full README is written at the end.

## Quick start

    python -m venv .venv
    source .venv/bin/activate          # Windows: .venv\Scripts\activate
    pip install -r requirements-dev.txt
    pip install -e .
    cp .env.example .env               # Windows: copy .env.example .env
    python -m reconmind                # startup check
    python scripts/seed_config.py      # create the database and load config/*.yaml
    pytest

Use `python scripts/seed_config.py --reset` to delete and rebuild the development database.
All data in this project is synthetic.
