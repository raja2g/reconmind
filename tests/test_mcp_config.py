"""Tests for reconmind.mcp_server.config and the server layer."""

from pathlib import Path

import pytest

from reconmind.mcp_server.config import ServerConfig, ServerConfigError

ROOT = Path(__file__).resolve().parents[1]


def test_defaults_resolve_against_the_base_folder(tmp_path):
    config = ServerConfig.from_env({"MCP_BASE_DIR": str(tmp_path)})
    base = tmp_path.resolve()
    assert config.kb_dir == base / "kb" and config.index_path == base / "data" / "kb_index.json"
    assert config.catalog_path == base / "config" / "exception_catalog.yaml"
    assert config.embedder == "tfidf" and config.min_score is None and config.auth_token == ""


def test_overrides_and_absolute_paths(tmp_path):
    config = ServerConfig.from_env({
        "MCP_BASE_DIR": str(tmp_path), "KB_DIR": "docs/kb", "KB_INDEX_PATH": str(tmp_path / "x.json"),
        "RAG_EMBEDDER": "OPENAI", "OPENAI_API_KEY": "sk-secret-1234567890", "RAG_MIN_SCORE": "0.25",
        "MCP_AUTH_TOKEN": "tok-secret"})
    assert config.kb_dir == tmp_path.resolve() / "docs" / "kb" and config.index_path == tmp_path / "x.json"
    assert config.embedder == "openai" and config.min_score == 0.25


def test_secrets_never_appear_in_the_representation(tmp_path):
    config = ServerConfig.from_env({"MCP_BASE_DIR": str(tmp_path), "OPENAI_API_KEY": "sk-secret-1234567890",
                                    "MCP_AUTH_TOKEN": "tok-secret"})
    assert "sk-secret" not in repr(config) and "tok-secret" not in repr(config)


def test_invalid_settings_are_reported_together(tmp_path):
    with pytest.raises(ServerConfigError) as caught:
        ServerConfig.from_env({"MCP_BASE_DIR": str(tmp_path), "RAG_EMBEDDER": "word2vec", "RAG_MIN_SCORE": "abc"})
    assert len(caught.value.problems) == 2
    with pytest.raises(ServerConfigError):
        ServerConfig.from_env({"MCP_BASE_DIR": str(tmp_path), "RAG_MIN_SCORE": "1.5"})
