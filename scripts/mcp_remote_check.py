r"""Check a deployed MCP server end to end.

Usage (PowerShell, from the repo root, with .env holding MCP_SERVER_URL and MCP_AUTH_TOKEN):
    python scripts/mcp_remote_check.py
    python scripts/mcp_remote_check.py --tool <tool_name> --args "{\"query\": \"tolerance\"}"

Steps: 1 health route, 2 /mcp without token must give 401, 3 list tools with token, 4 optional tool call.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _load_dotenv() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            value = value.split(" #", 1)[0]
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def _status(url: str, headers: dict | None = None, method: str = "GET") -> int:
    request = urllib.request.Request(url, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code


def main() -> int:
    _load_dotenv()
    parser = argparse.ArgumentParser()
    parser.add_argument("--tool")
    parser.add_argument("--args", default="{}")
    options = parser.parse_args()

    url = (os.environ.get("MCP_SERVER_URL") or os.environ.get("MCP_URL") or "").strip()
    token = os.environ.get("MCP_AUTH_TOKEN") or os.environ.get("MCP_TOKEN") or ""
    if not url or not token:
        print("Set MCP_SERVER_URL and MCP_AUTH_TOKEN in .env first.")
        return 2
    parts = urlsplit(url)
    base = f"{parts.scheme}://{parts.netloc}"
    failed = False

    code = _status(base + "/health")
    print(f"1. GET /health                  -> {code}  {'OK' if code == 200 else 'FAIL'}")
    failed |= code != 200

    code = _status(url, method="POST")
    print(f"2. {url.split(base)[-1] or '/'} without token   -> {code}  {'OK' if code == 401 else 'FAIL (expected 401)'}")
    failed |= code != 401

    from reconmind.ai.mcp_client import McpToolClient

    client = McpToolClient(mode="remote")
    try:
        names = client.list_tool_names()
        print(f"3. tools with token             -> {names}")
    except Exception as exc:  # noqa: BLE001
        print(f"3. tools with token             -> FAIL ({type(exc).__name__}: {exc})")
        return 1
    if options.tool:
        try:
            result = client.call_tool(options.tool, json.loads(options.args))
            text = json.dumps(result, indent=2, default=str)
            print(f"4. call {options.tool}\n{text[:1500]}")
        except Exception as exc:  # noqa: BLE001
            print(f"4. call {options.tool}          -> FAIL ({type(exc).__name__}: {exc})")
            failed = True
    print("\nRESULT:", "FAIL" if failed else "all checks passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
