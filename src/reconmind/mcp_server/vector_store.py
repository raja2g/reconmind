"""A small vector store: keep vectors, find the nearest ones.

Purpose:
    Hold the chunk vectors and answer "which chunks are most similar to this query vector?".
    This is what ChromaDB or FAISS do for millions of vectors; for about 50 policy chunks, a
    few lines of Python are enough and show exactly what a vector database computes.

Concepts used (good interview topics):
    * Cosine similarity: for unit-length vectors it is just the dot product, a number from
      -1 to 1 where larger means more alike.
    * Top-k search with a score threshold: take the k best, then drop anything below the
      threshold, so an unrelated question returns nothing instead of the least-bad chunk.
    * Metadata filter: restrict the search to chunks tagged with an exception category.
    * Deterministic ordering: ties are broken by chunk id.
    * A small interface (``add`` and ``search``) that a FAISS or Chroma adapter could also
      implement.

Used by:
    ``reconmind.mcp_server.rag``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from reconmind.mcp_server.kb import Chunk

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Hit:
    """A search result.

    Attributes:
        chunk: The matching chunk.
        score: Cosine similarity with the query.
    """

    chunk: Chunk
    score: float


class SimpleVectorStore:
    """Vectors in memory with cosine search.

    Attributes:
        dim: Length of every vector.
    """

    def __init__(self, dim: int) -> None:
        """Create an empty store.

        Args:
            dim: Vector length.
        """
        self.dim = dim
        self._chunks: list[Chunk] = []
        self._vectors: list[list[float]] = []

    def __len__(self) -> int:
        """Return the number of stored chunks."""
        return len(self._chunks)

    @property
    def chunks(self) -> list[Chunk]:
        """The stored chunks, in insertion order."""
        return list(self._chunks)

    @property
    def vectors(self) -> list[list[float]]:
        """The stored vectors, in insertion order."""
        return [list(v) for v in self._vectors]

    def add(self, chunk: Chunk, vector: list[float]) -> None:
        """Store a chunk with its vector.

        Args:
            chunk: The chunk.
            vector: Its unit-length vector.

        Raises:
            ValueError: If the vector has the wrong length.
        """
        if len(vector) != self.dim:
            raise ValueError(f"Vector has {len(vector)} numbers, the store expects {self.dim}")
        self._chunks.append(chunk)
        self._vectors.append(vector)

    def search(
        self,
        query: list[float],
        top_k: int = 4,
        category: str | None = None,
        min_score: float = 0.0,
    ) -> list[Hit]:
        """Find the chunks most similar to a query vector.

        Args:
            query: Unit-length query vector.
            top_k: Maximum number of results.
            category: Only consider chunks that mention this exception category.
            min_score: Drop results scoring below this similarity.

        Returns:
            Hits from best to worst.

        Raises:
            ValueError: If the query has the wrong length.
        """
        if len(query) != self.dim:
            raise ValueError(f"Query has {len(query)} numbers, the store expects {self.dim}")
        scored = [
            Hit(chunk, sum(q * v for q, v in zip(query, vector, strict=True)))
            for chunk, vector in zip(self._chunks, self._vectors, strict=True)
            if category is None or category in chunk.categories
        ]
        scored.sort(key=lambda hit: (-hit.score, hit.chunk.chunk_id))
        return [hit for hit in scored[: max(top_k, 0)] if hit.score >= min_score]
