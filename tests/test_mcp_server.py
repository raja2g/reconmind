"""Tests for the MCP layer. These need the mcp package (skipped without it)."""

import asyncio
from pathlib import Path

import pytest

pytest.importorskip("mcp")

from reconmind.mcp_server.embeddings import TfidfEmbedder  # noqa: E402
from reconmind.mcp_server.rag import KnowledgeBase, build_index  # noqa: E402
from reconmind.mcp_server.server import build_server  # noqa: E402
from reconmind.mcp_server.tools import ToolContext, load_catalog, load_currencies  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]


def _server(tmp_path):
    index = tmp_path / "index.json"
    build_index(ROOT / "kb", TfidfEmbedder(), index)
    context = ToolContext(KnowledgeBase.load(index), load_catalog(ROOT / "config" / "exception_catalog.yaml"),
                          load_currencies(ROOT / "config" / "currencies.yaml"))
    return build_server(context)


def test_the_server_lists_the_three_tools(tmp_path):
    tools = asyncio.run(_server(tmp_path).list_tools())
    tools = getattr(tools, "tools", tools)
    assert sorted(t.name for t in tools) == ["get_category_catalog", "search_policy_kb", "validate_netting"]
    assert all(t.description for t in tools)


def test_a_tool_can_be_called_through_the_server(tmp_path):
    result = asyncio.run(_server(tmp_path).call_tool("get_category_catalog", {"code": "E03"}))
    assert "Invoice posting is missing" in str(result)
