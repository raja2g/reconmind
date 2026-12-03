"""Talk to the MCP server over stdio and call each tool once.

Usage:
    python scripts/mcp_smoke_test.py

Purpose:
    Prove that the server really works end to end through the MCP protocol: start it as a child
    process, list its tools, call each of them and print the answers. Build the index first
    with ``python -m reconmind.mcp_server.build_index``.

Exit codes:
    0 every call worked, 1 something failed.

Note:
    Needs the ``mcp`` package (1.x supported; 2.x path untested).
"""

from __future__ import annotations

import asyncio
import json
import sys


CALLS = [
    ("search_policy_kb", {"query": "How many documents can be netted together?"}),
    ("search_policy_kb", {"query": "How do I bake bread?"}),
    ("get_category_catalog", {"code": "E03"}),
    ("validate_netting", {"lines": [
        {"doc_no": "L1", "role": "LEASING", "amount": "-900.00", "currency": "EUR"},
        {"doc_no": "I1", "role": "INVOICE", "amount": "500.00", "currency": "EUR"},
        {"doc_no": "I2", "role": "INVOICE", "amount": "400.00", "currency": "EUR"}]}),
]
EXPECTED_TOOLS = ["get_category_catalog", "search_policy_kb", "validate_netting"]


async def _exercise(list_tools, call_tool) -> int:
    """Call every tool once through the given client functions.

    Args:
        list_tools: Async function returning the tool listing.
        call_tool: Async function ``call_tool(name, arguments)``.

    Returns:
        0 if all calls worked, 1 otherwise.
    """
    listed = await list_tools()
    names = sorted(tool.name for tool in listed.tools)
    print("Tools:", names)
    failed = 0
    for name, arguments in CALLS:
        result = await call_tool(name, arguments)
        text = result.content[0].text if result.content else ""
        is_error = bool(getattr(result, "isError", getattr(result, "is_error", False)))
        print(f"\n{name} {json.dumps(arguments)[:70]}\n  error={is_error}\n  {text[:300]}")
        failed += is_error
    print("\nAll tool calls worked." if not failed else f"\n{failed} call(s) failed.")
    return 1 if failed or names != EXPECTED_TOOLS else 0


async def run() -> int:
    """Start the server over stdio, call every tool and report.

    Works with MCP SDK 1.x (ClientSession) and, untested, SDK 2.x (Client).

    Returns:
        0 if all calls worked, 1 otherwise.
    """
    from mcp import StdioServerParameters
    from mcp.client.stdio import stdio_client

    params = StdioServerParameters(command=sys.executable, args=["-m", "reconmind.mcp_server"])
    try:
        from mcp import Client  # SDK 2.x
    except ImportError:
        from mcp import ClientSession  # SDK 1.x

        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await _exercise(session.list_tools,
                                       lambda n, a: session.call_tool(n, arguments=a))
    async with Client(stdio_client(params)) as client:
        return await _exercise(client.list_tools, lambda n, a: client.call_tool(n, a))


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
