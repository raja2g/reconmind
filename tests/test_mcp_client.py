"""Tests for the MCP client mode logic, with the network and the local tools replaced by fakes."""
from types import SimpleNamespace

import pytest

from reconmind.ai import mcp_client
from reconmind.ai.mcp_client import (
    McpClientError,
    McpToolClient,
    McpToolError,
    McpUnavailable,
    parse_call_result,
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for key in ("MCP_MODE", "MCP_SERVER_URL", "MCP_URL", "MCP_AUTH_TOKEN", "MCP_TOKEN", "MCP_TIMEOUT_SECONDS"):
        monkeypatch.delenv(key, raising=False)


def _client(mode, remote=True):
    kwargs = {"url": "https://x.example/mcp", "token": "t" * 32} if remote else {}
    return McpToolClient(mode=mode, **kwargs)


def test_default_mode_is_auto():
    assert McpToolClient().mode == "auto"


def test_invalid_mode_rejected():
    with pytest.raises(ValueError):
        McpToolClient(mode="cloud")


def test_remote_mode_without_config_fails_at_creation():
    with pytest.raises(McpClientError):
        McpToolClient(mode="remote")


def test_from_settings_reads_mode_url_and_token():
    settings = SimpleNamespace(
        mcp_mode="local", mcp_url="https://x.example/mcp", mcp_token=SimpleNamespace(reveal=lambda: "t" * 32)
    )
    client = McpToolClient.from_settings(settings)
    assert client.mode == "local" and client.url == "https://x.example/mcp" and client.remote_configured


def test_env_fallback_names(monkeypatch):
    monkeypatch.setenv("MCP_URL", "https://y.example/mcp")
    monkeypatch.setenv("MCP_TOKEN", "k" * 32)
    client = McpToolClient()
    assert client.url == "https://y.example/mcp" and client.remote_configured


def test_auto_without_config_uses_local(monkeypatch):
    c = _client("auto", remote=False)
    monkeypatch.setattr(c, "_local_call", lambda n, a: {"via": "local", "n": n})
    monkeypatch.setattr(c, "_remote_call", lambda n, a: pytest.fail("remote must not be called"))
    assert c.call_tool("t")["via"] == "local"
    assert c.last_mode_used == "local"


def test_local_mode_never_touches_remote(monkeypatch):
    c = _client("local")
    monkeypatch.setattr(c, "_local_call", lambda n, a: "ok")
    monkeypatch.setattr(c, "_remote_call", lambda n, a: pytest.fail("remote must not be called"))
    assert c.call_tool("t") == "ok"


def test_auto_prefers_remote(monkeypatch):
    c = _client("auto")
    monkeypatch.setattr(c, "_remote_call", lambda n, a: "remote-answer")
    monkeypatch.setattr(c, "_local_call", lambda n, a: pytest.fail("local must not be called"))
    assert c.call_tool("t") == "remote-answer"
    assert c.last_mode_used == "remote"


def test_auto_falls_back_on_transport_error(monkeypatch):
    c = _client("auto")

    def boom(n, a):
        raise ConnectionError("down")

    monkeypatch.setattr(c, "_remote_call", boom)
    monkeypatch.setattr(c, "_local_call", lambda n, a: "local-answer")
    assert c.call_tool("t") == "local-answer"
    assert c.last_mode_used == "local"


def test_auto_does_not_fall_back_on_tool_error(monkeypatch):
    c = _client("auto")

    def tool_failed(n, a):
        raise McpToolError("bad arguments")

    monkeypatch.setattr(c, "_remote_call", tool_failed)
    monkeypatch.setattr(c, "_local_call", lambda n, a: pytest.fail("local must not be called"))
    with pytest.raises(McpToolError):
        c.call_tool("t")


def test_remote_mode_does_not_fall_back(monkeypatch):
    c = _client("remote")

    def boom(n, a):
        raise TimeoutError()

    monkeypatch.setattr(c, "_remote_call", boom)
    monkeypatch.setattr(c, "_local_call", lambda n, a: pytest.fail("local must not be called"))
    with pytest.raises(McpUnavailable):
        c.call_tool("t")


def test_error_message_does_not_leak_token(monkeypatch):
    c = _client("remote")

    def boom(n, a):
        raise ConnectionError("header Authorization: Bearer " + "t" * 32)

    monkeypatch.setattr(c, "_remote_call", boom)
    with pytest.raises(McpUnavailable) as info:
        c.call_tool("t")
    assert "t" * 32 not in str(info.value)


def test_parse_structured_result():
    res = SimpleNamespace(isError=False, content=[], structuredContent={"a": 1})
    assert parse_call_result(res) == {"a": 1}


def test_parse_unwraps_result_key():
    res = SimpleNamespace(isError=False, content=[], structuredContent={"result": [1, 2]})
    assert parse_call_result(res) == [1, 2]


def test_parse_json_text():
    text = SimpleNamespace(type="text", text='{"k": "v"}')
    res = SimpleNamespace(isError=False, content=[text], structuredContent=None)
    assert parse_call_result(res) == {"k": "v"}


def test_parse_plain_text():
    text = SimpleNamespace(type="text", text="hello")
    res = SimpleNamespace(isError=False, content=[text], structuredContent=None)
    assert parse_call_result(res) == "hello"


def test_parse_error_raises():
    text = SimpleNamespace(type="text", text="no such tool")
    res = SimpleNamespace(isError=True, content=[text], structuredContent=None)
    with pytest.raises(McpToolError, match="no such tool"):
        parse_call_result(res)


def test_local_call_passes_context_name_arguments(monkeypatch):
    calls = []
    built = []

    def invoke(context, name, arguments):
        calls.append((context, name, arguments))
        return {"ok": True}

    class FakeContext:
        @staticmethod
        def from_config(config):
            built.append(config)
            return "CTX"

    fake_tools = SimpleNamespace(invoke=invoke, ToolContext=FakeContext)
    monkeypatch.setattr(mcp_client, "_import", lambda name: fake_tools)
    monkeypatch.setattr(mcp_client, "_make_server_config", lambda: "CFG")
    client = McpToolClient(mode="local")
    assert client._local_call("tool", {"q": "a"}) == {"ok": True}
    client._local_call("tool2", {})
    assert calls == [("CTX", "tool", {"q": "a"}), ("CTX", "tool2", {})]
    assert built == ["CFG"]  # the context is built once and reused


def test_make_server_config_finds_a_factory(monkeypatch):
    class ServerConfig:
        @classmethod
        def from_env(cls):
            return cls()

    fake_module = SimpleNamespace(ServerConfig=ServerConfig)
    monkeypatch.setattr(mcp_client, "_import", lambda name: fake_module)
    assert isinstance(mcp_client._make_server_config(), ServerConfig)


def test_make_server_config_explains_failure(monkeypatch):
    class ServerConfig:
        def __init__(self, required):
            self.required = required

    fake_module = SimpleNamespace(ServerConfig=ServerConfig)
    monkeypatch.setattr(mcp_client, "_import", lambda name: fake_module)
    with pytest.raises(McpClientError, match="config.py"):
        mcp_client._make_server_config()
