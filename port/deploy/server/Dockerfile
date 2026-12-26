# Ultron server, non-root, single process.
#
#   docker build -f port/deploy/server/Dockerfile -t ultron-server .
#   docker run --rm -p 127.0.0.1:8000:8000 -v ultron-data:/data \
#       -e ULTRON_SERVER_API_KEY_FILE=/run/secrets/ultron-api-key ultron-server
#
# The public port belongs to a reverse proxy (see Caddyfile / nginx.conf); this
# image binds loopback inside its own network namespace and trusts the proxy.

# --- 1. web UI ------------------------------------------------------------
FROM node:22-bookworm-slim AS frontend
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

# --- 2. runtime ------------------------------------------------------------
FROM python:3.12-slim AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ULTRON_SERVER_FRONTEND_DIR=/app/frontend \
    XDG_CONFIG_HOME=/config \
    XDG_DATA_HOME=/data \
    XDG_STATE_HOME=/data \
    ULTRON_SERVER_HOST=0.0.0.0 \
    ULTRON_SERVER_PORT=8000

# ca-certificates for cloud model APIs; curl only for the healthcheck.
RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates curl \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml README.md ./
COPY src/ ./src/
COPY port/ ./port/
RUN pip install ./ && pip install -e ./port[server]

COPY --from=frontend /ui/dist ./frontend

# A dedicated unprivileged user: no shell, no home, fixed uid so bind mounts
# and `user:` in compose stay predictable.
RUN groupadd --gid 10001 ultron \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin ultron \
    && mkdir -p /data /config /run/secrets \
    && chown -R 10001:10001 /data /config
USER 10001:10001

EXPOSE 8000
VOLUME ["/data"]

# /healthz needs no key and no model call: a hung engine still answers here, so
# a restart actually gets triggered by "the process is wedged", not by "Ollama
# is slow today".
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8000/healthz || exit 1

ENTRYPOINT ["ultron-unix", "server"]
CMD ["run", "--host", "0.0.0.0", "--port", "8000", "--trust-proxy"]
