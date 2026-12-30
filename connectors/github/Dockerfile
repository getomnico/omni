# GitHub Connector Dockerfile

# Stage 1: Build the official GitHub MCP server (Go binary)
FROM golang:1.25-alpine AS mcp-builder

RUN apk add --no-cache git
RUN go install github.com/github/github-mcp-server/cmd/github-mcp-server@v1.0.0

# Stage 2: Install the connector and its locked dependencies
FROM python:3.11-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv

# The connector's lock file refers to the SDK as ../../sdk/python
COPY sdk/python /build/sdk/python
COPY connectors/github /build/connectors/github
WORKDIR /build/connectors/github
RUN uv sync --locked --no-dev --no-editable

# Stage 3: Production
FROM python:3.11-slim

WORKDIR /app

# Install runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

# Copy GitHub MCP server binary
COPY --from=mcp-builder /go/bin/github-mcp-server /usr/local/bin/

COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

# Copy entry point
COPY connectors/github/main.py /app/

ENV PYTHONUNBUFFERED=1

CMD ["python", "main.py"]
