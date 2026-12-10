"""HTTP entry point for the hosted MCP server (Railway).

Wraps the existing MCP server object with:
  * GET /health          no auth, used by Railway's health check
  * everything else      requires  Authorization: Bearer <MCP_AUTH_TOKEN>

Run:  python -m reconmind.mcp_server.http_app
Env:  MCP_AUTH_TOKEN (required, 16+ chars), PORT (Railway sets it), HOST,
      MCP_ALLOWED_HOSTS (comma list, e.g. reconmind-mcp.up.railway.app)

The middleware is plain ASGI (not BaseHTTPMiddleware) so streamed MCP responses are not buffered.
"""
from __future__ import annotations

import hmac
import importlib
import json
import logging
import os

log = logging.getLogger("reconmind.mcp_http")

HEALTH_PATH = "/health"
MIN_TOKEN_LENGTH = 16
SERVER_MODULE = "reconmind.mcp_server.server"


async def _send_json(send, status: int, payload: dict, extra_headers: list | None = None) -> None:
    body = json.dumps(payload).encode()
    headers = [
        (b"content-type", b"application/json"),
        (b"content-length", str(len(body)).encode()),
    ]
    headers.extend(extra_headers or [])
    await send({"type": "http.response.start", "status": status, "headers": headers})
    await send({"type": "http.response.body", "body": body})


class BearerAuthMiddleware:
    """Reject every HTTP request without the right bearer token, except GET /health."""

    def __init__(self, app, token: str, health_path: str = HEALTH_PATH):
        if not token or len(token) < MIN_TOKEN_LENGTH:
            raise ValueError(f"MCP_AUTH_TOKEN must be set and at least {MIN_TOKEN_LENGTH} characters long")
        self.app = app
        self._token = token.encode()
        self._health_path = health_path

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":  # lifespan etc. pass straight through
            await self.app(scope, receive, send)
            return
        if scope.get("path") == self._health_path and scope.get("method") == "GET":
            await _send_json(send, 200, {"status": "ok", "service": "reconmind-mcp"})
            return
        supplied = b""
        for key, value in scope.get("headers", []):
            if key == b"authorization":
                parts = value.split(None, 1)
                if len(parts) == 2 and parts[0].lower() == b"bearer":
                    supplied = parts[1].strip()
                break
        if not hmac.compare_digest(supplied, self._token):
            await _send_json(
                send, 401, {"error": "unauthorized"}, [(b"www-authenticate", b"Bearer")]
            )
            return
        await self.app(scope, receive, send)


def _find_mcp_object():
    """Find the MCP server object in reconmind.mcp_server.server without assuming its name."""
    mod = importlib.import_module(SERVER_MODULE)
    for name in ("mcp", "server", "app", "mcp_server"):
        obj = getattr(mod, name, None)
        if obj is not None and hasattr(obj, "streamable_http_app"):
            return obj
    for name in ("build_server", "create_server", "get_server", "build_mcp", "create_mcp", "make_server"):
        factory = getattr(mod, name, None)
        if callable(factory):
            if name == "build_server":
                from reconmind.mcp_server.config import ServerConfig
                from reconmind.mcp_server.tools import ToolContext

                context = ToolContext.from_config(ServerConfig.from_env())
                obj = factory(context)
            else:
                obj = factory()
            if hasattr(obj, "streamable_http_app"):
                return obj
    for obj in vars(mod).values():
        if hasattr(obj, "streamable_http_app") and hasattr(obj, "settings"):
            return obj
    raise RuntimeError(
        f"No object with streamable_http_app() found in {SERVER_MODULE}. "
        "Expose your FastMCP instance as 'mcp' or add a build_server() function."
    )


def _configure(mcp) -> None:
    """Hosting settings: stateless HTTP, and a Host-header policy that suits Railway."""
    settings = getattr(mcp, "settings", None)
    if settings is None:
        return
    if hasattr(settings, "stateless_http"):
        settings.stateless_http = True  # survives restarts; every call is self-contained
    try:
        from mcp.server.transport_security import TransportSecuritySettings
    except ImportError:
        return
    if not hasattr(settings, "transport_security"):
        return
    hosts = [h.strip() for h in os.environ.get("MCP_ALLOWED_HOSTS", "").split(",") if h.strip()]
    if hosts:
        allowed_hosts = hosts + [f"{h}:*" for h in hosts]
        allowed_origins = [f"https://{h}" for h in hosts] + [f"https://{h}:*" for h in hosts]
        settings.transport_security = TransportSecuritySettings(
            enable_dns_rebinding_protection=True,
            allowed_hosts=allowed_hosts,
            allowed_origins=allowed_origins,
        )
    else:
        # Without this the SDK may answer 421 "Invalid Host header" behind Railway's proxy.
        # The bearer token is what protects the server; set MCP_ALLOWED_HOSTS to tighten further.
        settings.transport_security = TransportSecuritySettings(enable_dns_rebinding_protection=False)


def build_app():
    token = os.environ.get("MCP_AUTH_TOKEN", "")
    mcp = _find_mcp_object()
    _configure(mcp)
    return BearerAuthMiddleware(mcp.streamable_http_app(), token)


def main() -> None:
    import uvicorn

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"))
    app = build_app()  # fails fast if the token is missing
    host = os.environ.get("HOST", "0.0.0.0")
    port = int(os.environ.get("PORT", "8000"))
    log.info("Starting MCP HTTP server on %s:%s (endpoint /mcp, health /health)", host, port)
    uvicorn.run(app, host=host, port=port, proxy_headers=True, forwarded_allow_ips="*")


if __name__ == "__main__":
    main()
