"""The ReconMind MCP server: policy search, the category catalog and a netting check.

Modules:
    config        server settings read from environment variables
    kb            split the markdown knowledge base into chunks with citations
    embeddings    turn text into vectors (offline TF-IDF embedder, or OpenAI)
    vector_store  store vectors and find the nearest ones (cosine similarity)
    rag           build and query the knowledge-base index (limited RAG)
    tools         the three tools as plain, testable Python functions
    server        the thin MCP layer (FastMCP) over those functions
    build_index   command that builds the index file

The tools are read-only and stateless. They read the knowledge base, the catalog and a
currency table, never the transaction database, so the server can run on a separate host
(Railway) while the data stays on your machine.
"""
