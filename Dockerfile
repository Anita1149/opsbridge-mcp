# syntax=docker/dockerfile:1.7
ARG PYTHON_VERSION=3.12

# --- build: resolve the locked environment with uv, install the project non-editable -----------
FROM python:${PYTHON_VERSION}-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv

WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project

COPY README.md ./
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable

# --- runtime: same base image (the venv's python symlink must match), no uv, no pip -----------
FROM python:${PYTHON_VERSION}-slim AS runtime

RUN rm -rf /usr/local/lib/python3*/site-packages/pip* /usr/local/bin/pip* \
    && groupadd --system --gid 10001 opsbridge \
    && useradd --system --uid 10001 --gid opsbridge --no-create-home \
       --shell /usr/sbin/nologin opsbridge

COPY --from=builder /app/.venv /app/.venv

ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    OPSBRIDGE_HTTP_HOST=0.0.0.0 \
    OPSBRIDGE_HTTP_PORT=8000

USER 10001:10001
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import os, urllib.request; urllib.request.urlopen(f\"http://127.0.0.1:{os.environ.get('OPSBRIDGE_HTTP_PORT', '8000')}/healthz\", timeout=3)"]

ENTRYPOINT ["opsbridge"]
CMD ["serve"]
