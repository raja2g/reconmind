"""Run the MCP server with ``python -m reconmind.mcp_server``."""

import sys

from reconmind.mcp_server.server import main

if __name__ == "__main__":
    sys.exit(main())
