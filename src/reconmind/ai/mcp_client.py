"""Client for the ReconMind MCP tools: remote (Railway) with a local fallback.

MCP_MODE:
  remote  always call the deployed server; fail if it is unreachable
  local   call reconmind.mcp_server.tools.invoke directly (same code, no network)
  auto    (default) try remote when MCP_SERVER_URL and MCP_AUTH_TOKEN are set, else/then local

Only transport problems trigger the fallback. If a tool itself reports an error, McpToolError is raised:
running the same tool locally would just fail the same way.

Env: MCP_MODE, MCP_SERVER_URL (full URL ending in /mcp), MCP_AUTH_TOKEN, MCP_TIMEOUT_SECONDS (default 30).
The token is never logged.
"""
from __future__ import annotations

import asyncio
import contextlib
import importlib
import inspect
import json
import logging
import os
from concurrent.futures import ThreadPoolExecutor
from typing import Any

log = logging.getLogger("reconmind.mcp_client")

MODES = ("auto", "remote", "local")


class McpClientError(RuntimeError):
    pass


class McpToolError(McpClientError):
    """The tool ran and reported an error."""


class McpUnavailable(McpClientError):
    """The remote server could not be reached or refused the request."""


def parse_call_result(result: Any) -> Any:
    """Turn an MCP CallToolResult into plain Python data."""
    content = getattr(result, "content", None) or []
    texts = [c.text for c in content if getattr(c, "type", "") == "text" and hasattr(c, "text")]
    if getattr(result, "isError", False):
        raise McpToolError("\n".join(texts) or "tool reported an error")
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        if isinstance(structured, dict) and set(structured) == {"result"}:
            return structured["result"]
        return structured
    joined = "\n".join(texts)
    try:
        return json.loads(joined)
    except ValueError:
        return joined


def _plain(value: Any) -> Any:
    if hasattr(value, "model_dump"):
        return value.model_dump()
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


@contextlib.asynccontextmanager
async def _open_transport(url: str, headers: dict, timeout: float):
    """Open the streamable HTTP transport; copes with the SDK 1.x and 2.x client names."""
    mod = importlib.import_module("mcp.client.streamable_http")
    new = getattr(mod, "streamable_http_client", None)
    old = getattr(mod, "streamablehttp_client", None)
    if new is not None:
        params = inspect.signature(new).parameters
        if "headers" in params:
            async with new(url, headers=headers) as streams:
                yield streams[0], streams[1]
            return
        if "http_client" in params:
            import httpx

            async with httpx.AsyncClient(headers=headers, timeout=timeout) as http_client:
                async with new(url, http_client=http_client) as streams:
                    yield streams[0], streams[1]
            return
    if old is None:
        raise McpClientError("No streamable HTTP client found in the installed mcp package")
    async with old(url, headers=headers, timeout=timeout) as streams:
        yield streams[0], streams[1]


def _run_sync(coro):
    """Run a coroutine from sync code, also when an event loop is already running (Streamlit, LangGraph)."""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


class McpToolClient:
    def __init__(self, mode: str | None = None, url: str | None = None,
                 token: str | None = None, timeout: float | None = None):
        self.mode = (mode or os.environ.get("MCP_MODE") or "auto").strip().lower()
        if self.mode not in MODES:
            raise ValueError(f"MCP_MODE must be one of {MODES}, got {self.mode!r}")
        self.url = (url if url is not None else os.environ.get("MCP_SERVER_URL", "")).strip()
        self._token = token if token is not None else os.environ.get("MCP_AUTH_TOKEN", "")
        self.timeout = float(timeout if timeout is not None else os.environ.get("MCP_TIMEOUT_SECONDS", "30"))
        self.last_mode_used: str | None = None
        if self.mode == "remote" and not self.remote_configured:
            raise McpClientError("MCP_MODE=remote needs MCP_SERVER_URL and MCP_AUTH_TOKEN")

    @property
    def remote_configured(self) -> bool:
        return bool(self.url and self._token)

    # -- public API ---------------------------------------------------------
    def call_tool(self, name: str, arguments: dict | None = None) -> Any:
        arguments = arguments or {}
        if self.mode == "local" or (self.mode == "auto" and not self.remote_configured):
            result = self._local_call(name, arguments)
            self.last_mode_used = "local"
            return result
        try:
            result = self._remote_call(name, arguments)
            self.last_mode_used = "remote"
            return result
        except McpToolError:
            raise
        except Exception as exc:  # transport problem
            if self.mode == "remote":
                raise McpUnavailable(f"remote MCP call failed: {type(exc).__name__}") from exc
            log.warning("Remote MCP unavailable (%s); falling back to local tools", type(exc).__name__)
            result = self._local_call(name, arguments)
            self.last_mode_used = "local"
            return result

    def list_tool_names(self) -> list[str]:
        if not self.remote_configured:
            raise McpUnavailable("list_tool_names needs a remote server (set MCP_SERVER_URL and MCP_AUTH_TOKEN)")
        return _run_sync(self._list_async())

    # -- remote -------------------------------------------------------------
    def _remote_call(self, name: str, arguments: dict) -> Any:
        return _run_sync(asyncio.wait_for(self._call_async(name, arguments), timeout=self.timeout))

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self._token}"}

    async def _call_async(self, name: str, arguments: dict) -> Any:
        from mcp import ClientSession

        async with _open_transport(self.url, self._headers(), self.timeout) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return parse_call_result(await session.call_tool(name, arguments))

    async def _list_async(self) -> list[str]:
        from mcp import ClientSession

        async with _open_transport(self.url, self._headers(), self.timeout) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return [t.name for t in (await session.list_tools()).tools]

    # -- local --------------------------------------------------------------
    def _local_call(self, name: str, arguments: dict) -> Any:
        tools = importlib.import_module("reconmind.mcp_server.tools")
        invoke = getattr(tools, "invoke")
        params = list(inspect.signature(invoke).parameters.values())
        if len(params) >= 2 and params[1].kind is inspect.Parameter.VAR_KEYWORD:
            call = lambda: invoke(name, **arguments)  # noqa: E731
        elif len(params) >= 2 and params[1].kind is inspect.Parameter.KEYWORD_ONLY:
            call = lambda: invoke(name, **{params[1].name: arguments})  # noqa: E731
        else:
            call = lambda: invoke(name, arguments)  # noqa: E731
        result = call()
        if inspect.isawaitable(result):
            result = _run_sync(result)
        return _plain(result)


def call_tool(name: str, arguments: dict | None = None) -> Any:
    """Convenience: one-off call using the environment configuration."""
    return McpToolClient().call_tool(name, arguments)
