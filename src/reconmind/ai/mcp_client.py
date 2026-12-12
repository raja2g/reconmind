"""Client for the ReconMind MCP tools: remote (Railway) with a local fallback.

MCP_MODE:
  remote  always call the deployed server; fail if it is unreachable
  local   run the tools in this process (same code as the server, no network)
  auto    try remote when a URL and token are configured, and fall back to local on network problems

Only transport problems trigger the fallback. A tool that reports an error raises McpToolError.
Configuration: build it from Settings (McpToolClient.from_settings) or from the environment.
Env names accepted: MCP_MODE, MCP_SERVER_URL or MCP_URL, MCP_AUTH_TOKEN or MCP_TOKEN, MCP_TIMEOUT_SECONDS.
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
_CONFIG_FACTORY_NAMES = (
    "from_env", "load", "load_config", "load_server_config", "get_config",
    "default", "build_config", "from_settings",
)


class McpClientError(RuntimeError):
    pass


class McpToolError(McpClientError):
    """The tool ran and reported an error."""


class McpUnavailable(McpClientError):
    """The remote server could not be reached or refused the request."""


def _import(name: str):
    return importlib.import_module(name)


def _env_first(*names: str) -> str:
    for name in names:
        value = os.environ.get(name)
        if value and value.strip():
            return value.strip()
    return ""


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


def _zero_required(fn) -> bool:
    try:
        params = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return False
    return all(
        p.default is not inspect.Parameter.empty
        or p.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD)
        for p in params
    )


def _make_server_config():
    """Build the MCP server's ServerConfig without knowing which factory the module offers."""
    cfg_mod = _import("reconmind.mcp_server.config")
    cls = getattr(cfg_mod, "ServerConfig", None)
    if cls is None:
        raise McpClientError("reconmind.mcp_server.config has no ServerConfig")
    candidates = []
    for name in _CONFIG_FACTORY_NAMES:
        for owner in (cfg_mod, cls):
            fn = getattr(owner, name, None)
            if callable(fn) and not isinstance(fn, type):
                candidates.append(fn)
    for fn in list(vars(cfg_mod).values()):
        if inspect.isfunction(fn):
            try:
                annotation = str(inspect.signature(fn).return_annotation)
            except (TypeError, ValueError):
                continue
            if "ServerConfig" in annotation:
                candidates.append(fn)
    candidates.append(cls)
    for fn in candidates:
        if not _zero_required(fn):
            continue
        try:
            obj = fn()
        except Exception:  # noqa: BLE001 - try the next factory
            continue
        if isinstance(obj, cls):
            return obj
    raise McpClientError(
        "Could not build ServerConfig automatically. Paste src/reconmind/mcp_server/config.py and server.py "
        "so the local tool context can be wired exactly."
    )


class McpToolClient:
    def __init__(self, mode: str | None = None, url: str | None = None,
                 token: str | None = None, timeout: float | None = None):
        self.mode = (mode or os.environ.get("MCP_MODE") or "auto").strip().lower()
        if self.mode not in MODES:
            raise ValueError(f"MCP mode must be one of {MODES}, got {self.mode!r}")
        self.url = (url if url is not None else _env_first("MCP_SERVER_URL", "MCP_URL")).strip()
        self._token = token if token is not None else _env_first("MCP_AUTH_TOKEN", "MCP_TOKEN")
        self.timeout = float(timeout if timeout is not None else os.environ.get("MCP_TIMEOUT_SECONDS", "30"))
        self.last_mode_used: str | None = None
        self._local_context = None
        if self.mode == "remote" and not self.remote_configured:
            raise McpClientError("MCP mode 'remote' needs a server URL and a token")

    @classmethod
    def from_settings(cls, settings: Any, timeout: float | None = None) -> "McpToolClient":
        token = getattr(settings, "mcp_token", None)
        token_text = token.reveal() if hasattr(token, "reveal") else (token or "")
        return cls(
            mode=getattr(settings, "mcp_mode", None),
            url=getattr(settings, "mcp_url", "") or "",
            token=token_text,
            timeout=timeout,
        )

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
            raise McpUnavailable("list_tool_names needs a remote server (set the URL and token)")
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
        tools = _import("reconmind.mcp_server.tools")
        if self._local_context is None:
            self._local_context = tools.ToolContext.from_config(_make_server_config())
        result = tools.invoke(self._local_context, name, arguments)
        if inspect.isawaitable(result):
            result = _run_sync(result)
        return _plain(result)


def call_tool(name: str, arguments: dict | None = None) -> Any:
    """Convenience: one-off call using the environment configuration."""
    return McpToolClient().call_tool(name, arguments)
