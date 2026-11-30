"""AI layer: LLM access, budget control, prompts and structured outputs.

Modules:
    budget       price lookup, cost arithmetic and the hard spending cap
    llm_client   one interface for OpenAI (live), a cache (replay) and a rule-based mock
    analysis     find the JSON in a reply and check it against the business rules
    schemas      the Pydantic contract of an analysis (typed, validated)
    prompts      versioned prompt files
    messages     build the agent's input from the database
    runs         write one row per LLM attempt to agent_runs
    analyze      the service: build input, call, validate, retry, log

The AI explains and classifies exceptions. It never clears, matches or changes data; Python's
rule engine stays the authority, and every AI answer is validated before anyone sees it.
"""
