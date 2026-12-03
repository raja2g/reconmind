"""Settings of the MCP server, read from environment variables.

Purpose:
    The server must run in two places: on your laptop and in a container on Railway. Both
    are configured with environment variables, so no setting is hard-coded and no secret is
    stored in the repository.

Concepts used:
    * Twelve-factor configuration (same idea as ``reconmind.settings``), kept separate
      because the server image must not need the application's database or .env file.
    * Fail fast with a list of every problem.

Used by:
    ``reconmind.mcp_server.server``, ``build_index`` and ``tools``.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

EMBEDDERS = ("tfidf", "openai")
DEFAULT_OPENAI_EMBEDDING_MODEL = "text-embedding-3-small"  # check the current model id


class ServerConfigError(ValueError):
    """Raised when the server settings are invalid."""

    def __init__(self, problems: list[str]) -> None:
        """Store the problems.

        Args:
            problems: One message per invalid setting.
        """
        self.problems = problems
        super().__init__("Invalid MCP server settings: " + "; ".join(problems))


@dataclass(frozen=True)
class ServerConfig:
    """Validated MCP server settings.

    Attributes:
        base_dir: Folder that relative paths are resolved against.
        kb_dir: Folder with the markdown knowledge base.
        index_path: Where the knowledge-base index file lives.
        catalog_path: The exception catalog YAML.
        currencies_path: The currency decimals YAML.
        embedder: "tfidf" (offline) or "openai".
        openai_api_key: Key for the OpenAI embedder (empty otherwise). Never logged.
        openai_embedding_model: Embedding model id.
        min_score: Search similarity threshold, or None to use the index default.
        auth_token: Bearer token for the HTTP transport (used from Day 9). Never logged.
    """

    base_dir: Path
    kb_dir: Path
    index_path: Path
    catalog_path: Path
    currencies_path: Path
    embedder: str
    openai_api_key: str = field(repr=False)
    openai_embedding_model: str
    min_score: float | None
    auth_token: str = field(repr=False)

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> ServerConfig:
        """Read the settings.

        Args:
            env: Variables to use instead of ``os.environ`` (for tests).

        Returns:
            The validated settings.

        Raises:
            ServerConfigError: If a value is invalid or a required value is missing.
        """
        source = os.environ if env is None else env
        problems: list[str] = []

        def text(name: str, default: str = "") -> str:
            return str(source.get(name, default)).strip()

        base = Path(text("MCP_BASE_DIR") or Path.cwd()).expanduser().resolve()

        def path(name: str, default: str) -> Path:
            chosen = Path(text(name, default)).expanduser()
            return chosen if chosen.is_absolute() else base / chosen

        embedder = text("RAG_EMBEDDER", "tfidf").lower()
        if embedder not in EMBEDDERS:
            problems.append(f"RAG_EMBEDDER must be one of {list(EMBEDDERS)}, got {embedder!r}")
        key = text("OPENAI_API_KEY")
        min_score_text = text("RAG_MIN_SCORE")
        min_score: float | None = None
        if min_score_text:
            try:
                min_score = float(min_score_text)
            except ValueError:
                problems.append(f"RAG_MIN_SCORE must be a number, got {min_score_text!r}")
            else:
                if not 0 <= min_score <= 1:
                    problems.append("RAG_MIN_SCORE must be between 0 and 1")
        if problems:
            raise ServerConfigError(problems)
        return cls(
            base_dir=base,
            kb_dir=path("KB_DIR", "kb"),
            index_path=path("KB_INDEX_PATH", "data/kb_index.json"),
            catalog_path=path("CATALOG_PATH", "config/exception_catalog.yaml"),
            currencies_path=path("CURRENCIES_PATH", "config/currencies.yaml"),
            embedder=embedder,
            openai_api_key=key,
            openai_embedding_model=text("RAG_OPENAI_EMBEDDING_MODEL", DEFAULT_OPENAI_EMBEDDING_MODEL),
            min_score=min_score,
            auth_token=text("MCP_AUTH_TOKEN"),
        )
