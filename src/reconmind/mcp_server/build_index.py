"""Build the knowledge-base index: ``python -m reconmind.mcp_server.build_index``.

Purpose:
    Read the markdown documents in ``kb/``, embed every chunk and write the index file the
    server loads. Run it again whenever a document changes.

Settings (environment variables):
    RAG_EMBEDDER   "tfidf" (default, offline, free) or "openai" (needs OPENAI_API_KEY and
                   costs a fraction of a cent for the whole knowledge base)
    KB_DIR, KB_INDEX_PATH, RAG_MIN_SCORE, RAG_OPENAI_EMBEDDING_MODEL   see config.py

Exit codes:
    0 success, 2 invalid settings or embedding failure.
"""

from __future__ import annotations

import json
import logging
import sys

from reconmind.logging_setup import configure_logging
from reconmind.mcp_server.config import ServerConfig, ServerConfigError
from reconmind.mcp_server.embeddings import EmbeddingError, TfidfEmbedder, OpenAIEmbedder
from reconmind.mcp_server.rag import build_index

logger = logging.getLogger(__name__)


def main() -> int:
    """Build the index from the environment settings and print a summary.

    Returns:
        The process exit code.
    """
    configure_logging(level="INFO", log_dir=None, to_file=False, console=True)
    try:
        config = ServerConfig.from_env()
        embedder = (
            OpenAIEmbedder(config.openai_embedding_model, config.openai_api_key)
            if config.embedder == "openai" else TfidfEmbedder()
        )
        summary = build_index(config.kb_dir, embedder, config.index_path, config.min_score)
    except (ServerConfigError, EmbeddingError, FileNotFoundError) as error:
        logger.error("Cannot build the index: %s", error)
        return 2
    print(json.dumps({**summary, "index_path": str(config.index_path)}, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
