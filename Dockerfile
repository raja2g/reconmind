# ReconMind MCP server only (the app itself runs locally).
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTHONPATH=/app/src

WORKDIR /app

COPY requirements-mcp.txt .
RUN pip install --no-cache-dir -r requirements-mcp.txt

COPY src ./src
COPY config ./config
COPY kb ./kb

# Build the search index into the image. If your build_index needs arguments, or the index is
# committed to git instead, edit or remove this line (see docs/deploy_railway.md).
RUN python -m reconmind.mcp_server.build_index

RUN useradd --create-home app && chown -R app:app /app
USER app

# Railway injects PORT; http_app reads it.
CMD ["python", "-m", "reconmind.mcp_server.http_app"]
