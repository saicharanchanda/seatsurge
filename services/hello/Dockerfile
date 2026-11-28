# syntax=docker/dockerfile:1.7
# Build context: repository root (so libs/common and uv.lock are available).
#   docker build -f services/hello/Dockerfile .
# To create a new service: copy services/hello and replace "hello" in this file and in pyproject.toml.

ARG PYTHON_IMAGE=python:3.14.10-slim-trixie
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.10
ARG SERVICE=hello

FROM ${UV_IMAGE} AS uv

# ---- builder: resolve and install locked deps into /opt/venv ----------------
FROM ${PYTHON_IMAGE} AS builder
ARG SERVICE
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src

# 1) Dependencies only: this layer is cached until uv.lock or a pyproject changes.
COPY pyproject.toml uv.lock ./
COPY libs/common/pyproject.toml libs/common/pyproject.toml
COPY services/${SERVICE}/pyproject.toml services/${SERVICE}/pyproject.toml
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package ${SERVICE} --no-install-workspace

# 2) Workspace code: libs/common is installed non-editable, so the runtime image needs no /src.
COPY libs/common libs/common
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --package ${SERVICE} --no-editable

# ---- runtime: venv + app code, non-root, no build tools ------------------------
FROM ${PYTHON_IMAGE} AS runtime
ARG SERVICE
RUN groupadd --system --gid 10001 app \
 && useradd --system --uid 10001 --gid app --no-create-home --shell /usr/sbin/nologin app
COPY --from=builder /opt/venv /opt/venv
# Code (app/ plus migrations/ and alembic.ini where present) owned by root and read-only for the app
# user: a compromised process can't rewrite itself. .dockerignore keeps tests and docs out.
COPY services/${SERVICE}/ /srv/
WORKDIR /srv
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
# Uvicorn handles SIGTERM: stops accepting, drains in-flight requests (max 20s), runs lifespan shutdown.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--proxy-headers", "--forwarded-allow-ips", "*", \
     "--timeout-graceful-shutdown", "20"]
