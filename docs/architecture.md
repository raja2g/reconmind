# Architecture

```mermaid
flowchart TD
    F[CSV or Excel export] --> I[Ingest and validate]
    I --> DB[(SQLite: rows, exceptions, audit)]
    DB --> R{Python rule engine}
    R -->|exact match| C[Cleared by RULE_ENGINE]
    R -->|held line| S
    R -->|exception| A
    subgraph A[Agent graph]
        direction LR
        L[load] --> P[retrieve policy] --> N[investigate] --> K[classify] --> V[verify netting] --> G[validate] --> T[route]
    end
    P <--> M[MCP server: policy KB and catalog]
    K <--> O[LLM provider with budget guard]
    A --> S[SME review: Streamlit or CLI]
    S -->|approve, reject, request information| DB
```

The MCP server runs locally, with the same code deployable to Railway. It never reads the transaction database.
