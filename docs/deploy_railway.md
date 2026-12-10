# Deploying the MCP server to Railway

Only the MCP server is deployed. The app, the database and the agent stay on your laptop.

## 1. Make a token (once)
    python -c "import secrets; print(secrets.token_urlsafe(32))"
Keep it private. It goes in Railway and in your local `.env`. Never commit it.

## 2. Test the container locally first (optional, needs Docker Desktop)
    docker build -t reconmind-mcp .
    docker run --rm -p 8000:8000 -e MCP_AUTH_TOKEN=<token> reconmind-mcp
    curl http://localhost:8000/health

## 3. Deploy
1. Push the repo to GitHub (private is fine).
2. Railway: New Project, Deploy from GitHub repo, pick `raja2g/reconmind`. `railway.json` selects the Dockerfile.
3. Variables tab: add `MCP_AUTH_TOKEN` = your token.
4. Settings, Networking: Generate Domain. Note the host, e.g. `reconmind-mcp-production.up.railway.app`.
5. Variables: add `MCP_ALLOWED_HOSTS` = that host (no https://). Railway redeploys.
6. Wait for the deployment to turn green (health check is `/health`).

## 4. Point your laptop at it (`.env`, never committed)
    MCP_MODE=auto
    MCP_SERVER_URL=https://<your-host>/mcp
    MCP_AUTH_TOKEN=<token>

## 5. Verify
    python scripts/mcp_remote_check.py
Expected: health 200, no-token request 401, tool list printed. To call one tool:
    python scripts/mcp_remote_check.py --tool <tool_name> --args "{\"query\": \"tolerance\"}"

## Troubleshooting
| Symptom | Cause / fix |
|---|---|
| Build fails at build_index | The module needs arguments, or writes to a folder that does not exist. Edit that Dockerfile line. |
| ModuleNotFoundError at start | requirements-mcp.txt missed a package. Add it, push. |
| 421 Invalid Host header | `MCP_ALLOWED_HOSTS` is wrong; it must be the exact Railway host without https://. |
| 401 with the right token | Variable not saved or trailing space/newline in `.env`. |
| First call very slow | The service was asleep (Free plan) or just restarted. `MCP_MODE=auto` falls back to local after the timeout. |

## Cost (checked 3 Dec 2026, verify on railway.com/pricing)
New accounts get a 30-day trial with a one-time $5 grant. After that the Free plan gives $1 of usage a month, with services
that sleep when idle. The Hobby plan is $5 a month and includes $5 of usage. This is separate from the $5 OpenAI budget.
