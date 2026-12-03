"""Build and query the knowledge-base index (a deliberately limited RAG).

Purpose:
    RAG means retrieval-augmented generation: before the AI answers, it retrieves the
    relevant policy text and cites it. This module builds the index from the markdown files
    and answers searches with the best chunks, their sources and similarity scores, or with
    an honest "not found".

Concepts used (good interview topics):
    * The RAG pipeline in miniature: load, chunk, embed, store, retrieve. Generation is done
      by the agent (Day 10) using these results.
    * Citations: every result carries its file and section, so an answer can be traced.
    * Hallucination control by refusal: a query whose best similarity is below the threshold
      returns found=False. The agent is told to say the policy does not cover it.
    * The index file records which embedder built it and its settings, so a mismatch is
      detected instead of silently giving wrong results.
    * Build once, query many times: the index is built when you deploy (or by a command), so
      at query time only the question is embedded.
    * Deliberately limited: vector search only. Hybrid keyword search and reranking would be
      the next step.

Used by:
    ``reconmind.mcp_server.tools`` and ``reconmind.mcp_server.build_index``.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from reconmind.mcp_server.embeddings import Embedder, EmbeddingError, build_embedder
from reconmind.mcp_server.kb import Chunk, load_chunks
from reconmind.mcp_server.vector_store import SimpleVectorStore

logger = logging.getLogger(__name__)

INDEX_VERSION = 1
NOT_FOUND_MESSAGE = (
    "The policy documents do not cover this question. Say so; do not guess or invent a rule."
)
_VECTOR_DECIMALS = 6


class IndexError_(RuntimeError):
    """Raised when the index file is missing, damaged or of an unsupported version."""


@dataclass
class SearchResult:
    """The answer to one search.

    Attributes:
        query: The question searched.
        found: True if at least one chunk scored above the threshold.
        results: Matching chunks as dictionaries (rank, citation, score, source, section,
            categories, text), best first.
        message: Guidance for the agent when nothing was found.
        min_score: The threshold that was applied.
    """

    query: str
    found: bool
    results: list[dict[str, Any]] = field(default_factory=list)
    message: str = ""
    min_score: float = 0.0

    def as_dict(self) -> dict[str, Any]:
        """Return the result as a JSON-serialisable dictionary."""
        return {"query": self.query, "found": self.found, "results": self.results,
                "message": self.message, "min_score": self.min_score}


def build_index(
    kb_dir: Path, embedder: Embedder, index_path: Path, min_score: float | None = None
) -> dict[str, Any]:
    """Chunk the knowledge base, embed every chunk and write the index file.

    Args:
        kb_dir: Folder with the markdown documents.
        embedder: The embedder to use.
        index_path: Where to write the JSON index (parent folders are created).
        min_score: Similarity threshold to store. Defaults to the embedder's own default.

    Returns:
        A summary: chunks, documents, dimension, embedder name and threshold.

    Raises:
        FileNotFoundError: If the folder has no markdown files.
        reconmind.mcp_server.embeddings.EmbeddingError: If embedding fails.
    """
    chunks = load_chunks(kb_dir)
    embedder.fit([c.text for c in chunks])
    vectors = embedder.embed([c.text for c in chunks])
    threshold = embedder.default_min_score if min_score is None else min_score
    payload = {
        "version": INDEX_VERSION,
        "embedder": {"name": embedder.name, "dim": len(vectors[0]), "state": embedder.state()},
        "min_score": threshold,
        "chunks": [
            {"chunk_id": c.chunk_id, "source": c.source, "section": c.section,
             "categories": list(c.categories), "text": c.text,
             "vector": [round(x, _VECTOR_DECIMALS) for x in v]}
            for c, v in zip(chunks, vectors, strict=True)
        ],
    }
    index_path.parent.mkdir(parents=True, exist_ok=True)
    index_path.write_text(json.dumps(payload, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    summary = {"chunks": len(chunks), "documents": len({c.source for c in chunks}),
               "dim": len(vectors[0]), "embedder": embedder.name, "min_score": threshold}
    logger.info("Built index %s: %s", index_path, summary)
    return summary


class KnowledgeBase:
    """A loaded index that can be searched.

    Attributes:
        embedder_name: Name of the embedder that built the index.
        min_score: Default similarity threshold stored in the index.
    """

    def __init__(self, store: SimpleVectorStore, embedder: Embedder, min_score: float) -> None:
        """Create a knowledge base from its parts (use ``load`` for a file).

        Args:
            store: The vector store.
            embedder: The embedder used to embed queries.
            min_score: Default threshold.
        """
        self._store = store
        self._embedder = embedder
        self.embedder_name = embedder.name
        self.min_score = min_score

    @classmethod
    def load(cls, index_path: Path, api_key: str = "", sdk_client: Any | None = None) -> KnowledgeBase:
        """Load an index file.

        Args:
            index_path: The JSON index.
            api_key: Key for an OpenAI-built index.
            sdk_client: Injected SDK client (tests).

        Returns:
            The knowledge base.

        Raises:
            IndexError_: If the file is missing, damaged or has an unsupported version.
            reconmind.mcp_server.embeddings.EmbeddingError: If the embedder cannot be created.
        """
        if not index_path.is_file():
            raise IndexError_(
                f"Index file not found: {index_path}. Build it with: python -m reconmind.mcp_server.build_index"
            )
        try:
            data = json.loads(index_path.read_text(encoding="utf-8"))
            if data["version"] != INDEX_VERSION:
                raise IndexError_(f"Unsupported index version {data['version']}")
            meta = data["embedder"]
            store = SimpleVectorStore(int(meta["dim"]))
            for item in data["chunks"]:
                chunk = Chunk(item["chunk_id"], item["source"], item["section"],
                              tuple(item["categories"]), item["text"])
                store.add(chunk, [float(x) for x in item["vector"]])
        except (KeyError, ValueError, TypeError) as error:
            raise IndexError_(f"Index file {index_path} is damaged: {error}") from error
        embedder = build_embedder(meta["name"], meta.get("state"), api_key, sdk_client)
        logger.info("Loaded index with %d chunks (embedder %s)", len(store), meta["name"])
        return cls(store, embedder, float(data["min_score"]))

    def __len__(self) -> int:
        """Return the number of chunks in the index."""
        return len(self._store)

    def search(
        self, query: str, top_k: int = 4, category: str | None = None, min_score: float | None = None
    ) -> SearchResult:
        """Search the knowledge base.

        Args:
            query: The question.
            top_k: Maximum number of chunks.
            category: Only chunks that mention this exception category (E01 to E10).
            min_score: Threshold override.

        Returns:
            The result; ``found`` is False when nothing scores above the threshold.

        Raises:
            reconmind.mcp_server.embeddings.EmbeddingError: If the query cannot be embedded.
        """
        threshold = self.min_score if min_score is None else min_score
        vector = self._embedder.embed([query])[0]
        hits = self._store.search(vector, top_k, category, threshold)
        results = [
            {"rank": rank, "citation": hit.chunk.chunk_id, "score": round(hit.score, 4),
             "source": hit.chunk.source, "section": hit.chunk.section,
             "categories": list(hit.chunk.categories), "text": hit.chunk.text}
            for rank, hit in enumerate(hits, start=1)
        ]
        return SearchResult(
            query=query, found=bool(results), results=results,
            message="" if results else NOT_FOUND_MESSAGE, min_score=threshold,
        )
