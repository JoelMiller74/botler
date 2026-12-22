FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    UV_SYSTEM_PYTHON=1 \
    UV_COMPILE_BYTECODE=1

# Install uv for fast, deterministic dependency resolution
COPY --from=ghcr.io/astral-sh/uv:0.7 /uv /usr/local/bin/uv

WORKDIR /app

COPY pyproject.toml ./
COPY src/ ./src/
COPY mcp_servers.json ./mcp_servers.json

RUN uv pip install --system --prerelease=if-necessary-or-explicit .

# Create non-root runtime user and persistent data directory
RUN groupadd --gid 1000 appuser \
    && useradd --uid 1000 --gid 1000 --shell /usr/sbin/nologin --create-home appuser \
    && mkdir -p /data \
    && chown -R appuser:appuser /app /data

USER appuser

EXPOSE 8200

CMD ["sh", "-c", "uvicorn botler.app:app --host 0.0.0.0 --port 8200 --workers ${BOTLER_WORKERS:-2}"]
