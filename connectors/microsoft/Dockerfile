# Microsoft 365 Connector Dockerfile

FROM python:3.11-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.10.9 /uv /bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv

# The connector's lock file refers to the SDK as ../../sdk/python
COPY sdk/python /build/sdk/python
COPY connectors/microsoft /build/connectors/microsoft
WORKDIR /build/connectors/microsoft
RUN uv sync --locked --no-dev --no-editable

# Production stage
FROM python:3.11-slim

WORKDIR /app

# Install runtime dependencies
RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates \
    && rm -rf /var/lib/apt/lists/*

COPY --from=builder /app/.venv /app/.venv
ENV PATH="/app/.venv/bin:$PATH"

# Copy entry point
COPY connectors/microsoft/main.py /app/

ENV PYTHONUNBUFFERED=1

CMD ["python", "main.py"]
