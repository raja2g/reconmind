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
    for key in ("MCP_MODE", "MCP_SERVER_URL", "MCP_AUTH_TOKEN", "MCP_TIMEOUT_SECONDS"):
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


def test_local_call_adapts_to_invoke_signature(monkeypatch):
    calls = []

    def invoke(name, arguments):
        calls.append((name, arguments))
        return '{"x": 1}'

    fake = SimpleNamespace(invoke=invoke)
    monkeypatch.setattr(mcp_client.importlib, "import_module", lambda n: fake)
    assert McpToolClient(mode="local")._local_call("tool", {"q": "a"}) == {"x": 1}
    assert calls == [("tool", {"q": "a"})]


def test_local_call_with_kwargs_signature(monkeypatch):
    def invoke(name, **kwargs):
        return {"name": name, **kwargs}

    fake = SimpleNamespace(invoke=invoke)
    monkeypatch.setattr(mcp_client.importlib, "import_module", lambda n: fake)
    assert McpToolClient(mode="local")._local_call("tool", {"q": "a"}) == {"name": "tool", "q": "a"}
