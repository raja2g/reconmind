"""Tests for the bearer-auth middleware, driven directly through the ASGI interface (no extra packages)."""
import asyncio
from types import SimpleNamespace

import pytest

from reconmind.mcp_server import config, http_app, tools
from reconmind.mcp_server.http_app import BearerAuthMiddleware

TOKEN = "t" * 32


async def _inner(scope, receive, send):
    await send({"type": "http.response.start", "status": 200, "headers": []})
    await send({"type": "http.response.body", "body": b"inner"})


def _request(app, path="/mcp", method="GET", auth=None):
    headers = []
    if auth is not None:
        headers.append((b"authorization", auth.encode()))
    scope = {"type": "http", "path": path, "method": method, "headers": headers}
    sent = []

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message):
        sent.append(message)

    asyncio.run(app(scope, receive, send))
    status = sent[0]["status"]
    body = b"".join(m.get("body", b"") for m in sent[1:])
    return status, body


@pytest.fixture
def app():
    return BearerAuthMiddleware(_inner, TOKEN)


def test_health_needs_no_token(app):
    status, body = _request(app, path="/health")
    assert status == 200 and b"ok" in body


def test_missing_token_is_401(app):
    assert _request(app)[0] == 401


def test_wrong_token_is_401(app):
    assert _request(app, auth="Bearer " + "x" * 32)[0] == 401


def test_wrong_scheme_is_401(app):
    assert _request(app, auth="Basic " + TOKEN)[0] == 401


def test_right_token_reaches_inner_app(app):
    status, body = _request(app, auth="Bearer " + TOKEN)
    assert status == 200 and body == b"inner"


def test_scheme_is_case_insensitive(app):
    assert _request(app, auth="bearer " + TOKEN)[0] == 200


def test_health_is_get_only(app):
    assert _request(app, path="/health", method="POST")[0] == 401


def test_short_or_empty_token_refused_at_startup():
    with pytest.raises(ValueError):
        BearerAuthMiddleware(_inner, "short")
    with pytest.raises(ValueError):
        BearerAuthMiddleware(_inner, "")


def test_lifespan_scope_passes_through():
    seen = []

    async def inner(scope, receive, send):
        seen.append(scope["type"])

    mw = BearerAuthMiddleware(inner, TOKEN)
    asyncio.run(mw({"type": "lifespan"}, None, None))
    assert seen == ["lifespan"]


def test_build_server_factory_receives_configured_context(monkeypatch):
    context = object()

    class Server:
        def streamable_http_app(self):
            return _inner

    def build_server(received_context):
        assert received_context is context
        return Server()

    monkeypatch.setattr(
        http_app.importlib,
        "import_module",
        lambda _: SimpleNamespace(build_server=build_server),
    )
    monkeypatch.setattr(config.ServerConfig, "from_env", lambda: object())
    monkeypatch.setattr(tools.ToolContext, "from_config", lambda _: context)

    assert http_app._find_mcp_object().__class__ is Server
