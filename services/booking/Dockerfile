# syntax=docker/dockerfile:1.7
# Build context: repository root (so libs/common and uv.lock are available).
#   docker build -f services/booking/Dockerfile .
# Same template for every Python service (services/hello is the reference).
#
# Size: Alpine (musl) base, deps installed from musllinux wheels, no compiler in the final image, pip /
# ensurepip / IDLE / the stdlib test suite removed, and no precompiled bytecode for site-packages
# (BYTECODE=0; set 1 to trade ~60 MB for a faster cold start).

ARG PYTHON_IMAGE=python:3.14.10-alpine3.24
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.13.10
ARG SERVICE=booking
ARG BYTECODE=0

FROM ${UV_IMAGE} AS uv

# ---- builder: resolve and install locked deps into /opt/venv ----------------
FROM ${PYTHON_IMAGE} AS builder
ARG SERVICE
ARG BYTECODE
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=${BYTECODE} \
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
    uv sync --frozen --no-dev --package ${SERVICE} --no-editable \
 && find /opt/venv -name '__pycache__' -type d -prune -exec rm -rf {} + \
 && if [ "$BYTECODE" = "1" ]; then /opt/venv/bin/python -m compileall -q /opt/venv; fi

# 3) Slim the venv: strip debug symbols from compiled extensions (uvloop, asyncpg, pydantic-core, …:
#    ~45 MB → ~16 MB) and drop C/Cython sources that wheels ship but nothing imports.
RUN apk add --no-cache binutils >/dev/null \
 && find /opt/venv -name '*.so*' -type f -exec strip --strip-unneeded {} + \
 && find /opt/venv \( -name '*.c' -o -name '*.h' -o -name '*.pyx' -o -name '*.pxd' -o -name '*.cpp' \) \
         -type f -delete

# ---- python-min: the base image minus what a service never needs -----------------
# Nothing installs packages at runtime: drop pip/ensurepip, IDLE, Tk and the stdlib test suite. Deleting in
# a layer on top of the base would not shrink the image, so the trimmed filesystem is copied into scratch.
FROM ${PYTHON_IMAGE} AS python-min
RUN rm -rf /usr/local/lib/python3.14/ensurepip /usr/local/lib/python3.14/idlelib \
           /usr/local/lib/python3.14/test /usr/local/lib/python3.14/tkinter \
           /usr/local/lib/python3.14/turtledemo /usr/local/lib/python3.14/site-packages/pip* \
           /usr/local/bin/pip* /usr/local/bin/idle* /usr/local/bin/pydoc* \
 && addgroup -S -g 10001 app \
 && adduser -S -D -H -u 10001 -G app -s /sbin/nologin app

# ---- runtime: trimmed Python + venv + app code, non-root, no build tools --------
FROM scratch AS runtime
ARG SERVICE
COPY --from=python-min / /
COPY --from=builder /opt/venv /opt/venv
# Code (app/ plus migrations/ and alembic.ini where present) owned by root and read-only for the app
# user: a compromised process can't rewrite itself. .dockerignore keeps tests and docs out.
COPY services/${SERVICE}/ /srv/
WORKDIR /srv
# scratch starts with no environment: set what the python base image would have set.
ENV PATH=/opt/venv/bin:/usr/local/bin:/usr/local/sbin:/usr/sbin:/usr/bin:/sbin:/bin \
    LANG=C.UTF-8 \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    # Trust X-Forwarded-For/-Proto only from this proxy address (Compose sets Traefik's IP).
    FORWARDED_ALLOW_IPS=127.0.0.1
USER 10001:10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=2)"]
# Uvicorn handles SIGTERM: stops accepting, drains in-flight requests (max 20s), runs lifespan shutdown.
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--proxy-headers", \
     "--timeout-graceful-shutdown", "20"]
