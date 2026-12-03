"""The MCP layer: register the three tools with the MCP library and run the server.

Purpose:
    Make the tools in ``tools.py`` available to any MCP client. This file contains no
    business logic. It only wraps each function so the library can describe it to a client
    and call it.

Concepts used (good interview topics):
    * MCP (Model Context Protocol): a standard way for an AI application to discover and call
      tools over a transport. The client asks "which tools exist?" and the server answers with
      names, descriptions and input schemas.
    * Two transports: ``stdio`` (the client starts the server as a child process; used
      locally) and ``streamable-http`` (a web server; used on Railway from Day 9).
    * stdout is the protocol channel in stdio mode, so all logging goes to stderr. A stray
      print would corrupt the conversation.
    * MCP tools vs LangChain tools: a LangChain tool is a Python function inside one process;
      an MCP tool is a service any client can call, so it can live on another machine.

Used by:
    ``python -m reconmind.mcp_server`` and the smoke-test script.

Note:
    This layer needs the ``mcp`` package, pinned to 1.x in requirements.txt (FastMCP,
    ``@mcp.tool()``, ``run(transport=...)``). SDK 2.x renamed FastMCP to MCPServer and moved the
    transport settings; a fallback is included but untested. The plain functions in ``tools.py``
    are what the unit tests cover.
"""

from __future__ import annotations

import argparse
import logging
import sys
from typing import Any

from reconmind.logging_setup import configure_logging
from reconmind.mcp_server import tools
from reconmind.mcp_server.config import ServerConfig, ServerConfigError
from reconmind.mcp_server.embeddings import EmbeddingError
from reconmind.mcp_server.rag import IndexError_

logger = logging.getLogger(__name__)

SERVER_NAME = "reconmind-policy"
TRANSPORTS = ("stdio", "streamable-http")


def build_server(context: tools.ToolContext, host: str = "127.0.0.1", port: int = 8000) -> Any:
    """Create the FastMCP server with the three tools registered.

    Args:
        context: The tool context (knowledge base, catalog, currencies).
        host: Host for the HTTP transport.
        port: Port for the HTTP transport.

    Returns:
        The FastMCP server object.

    Raises:
        ImportError: If the ``mcp`` package is not installed.
    """
    try:
        from mcp.server.fastmcp import FastMCP  # SDK 1.x (supported, pinned in requirements)
    except ImportError:
        from mcp.server import MCPServer as FastMCP  # SDK 2.x renamed the class (beta, untested)

    try:
        server = FastMCP(SERVER_NAME, host=host, port=port)
    except TypeError:  # SDK 2.x moved host and port off the constructor
        server = FastMCP(SERVER_NAME)
        settings = getattr(server, "settings", None)
        for name, value in (("host", host), ("port", port)):
            if settings is not None and hasattr(settings, name):
                setattr(settings, name, value)

    @server.tool()
    def search_policy_kb(query: str, top_k: int = 4, category: str | None = None) -> dict[str, Any]:
        """Search the ReconMind policy documents and return cited passages.

        If found is false, the documents do not cover the question: say so and do not invent
        a rule. Use category (E01 to E10) to restrict the search to one exception category.
        """
        return tools.search_policy_kb(context, query, top_k, category)

    @server.tool()
    def get_category_catalog(code: str | None = None) -> dict[str, Any]:
        """Return the exception categories E01 to E10 with signals and expected comments.

        E04, E05 and E10 cannot be detected from data; choose them only on an SME instruction.
        """
        return tools.get_category_catalog(context, code)

    @server.tool()
    def validate_netting(lines: list[dict[str, Any]], max_per_side: int = 8) -> dict[str, Any]:
        """Check with exact arithmetic that a proposed set of documents nets to zero.

        Each line needs doc_no, role (LEASING is negative; INVOICE, CREDIT, ADJUSTMENT or
        GOODSRECEIPT are positive), amount and currency.
        """
        return tools.validate_netting(context, lines, max_per_side)

    return server


def run_server(server: Any, transport: str, host: str, port: int) -> None:
    """Run the server on a transport.

    Args:
        server: The server from ``build_server``.
        transport: "stdio" or "streamable-http".
        host: Host for the HTTP transport.
        port: Port for the HTTP transport.
    """
    if transport == "stdio":
        server.run(transport="stdio")
        return
    try:
        server.run(transport=transport, host=host, port=port)  # SDK 2.x style
    except TypeError:
        server.run(transport=transport)  # SDK 1.x: host and port were set on the server


def main(argv: list[str] | None = None) -> int:
    """Start the server.

    Args:
        argv: Argument list for testing; defaults to ``sys.argv``.

    Returns:
        Exit code: 0 after a clean stop, 2 for a configuration or index problem.
    """
    parser = argparse.ArgumentParser(description="ReconMind MCP server")
    parser.add_argument("--transport", choices=TRANSPORTS, default="stdio")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args(argv)

    configure_logging(level="INFO", log_dir=None, to_file=False, console=True)  # stderr only
    try:
        config = ServerConfig.from_env()
        context = tools.ToolContext.from_config(config)
    except (ServerConfigError, IndexError_, EmbeddingError, FileNotFoundError) as error:
        logger.error("Cannot start the MCP server: %s", error)
        return 2
    server = build_server(context, args.host, args.port)
    logger.info("Starting %s over %s (%d policy chunks)", SERVER_NAME, args.transport,
                len(context.knowledge_base))
    run_server(server, args.transport, args.host, args.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
