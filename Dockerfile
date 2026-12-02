# syntax=docker/dockerfile:1

# --- 1. the settings UI (React) -------------------------------------------------------------------------------
FROM node:22-alpine AS web
WORKDIR /src/web
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
# vite writes to ../src/kindle_update/webui/dist
RUN mkdir -p ../src/kindle_update/webui && npm run build

# --- 2. the Python app ----------------------------------------------------------------------------------------
FROM python:3.12-slim AS app
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv

ENV PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH" \
    TZ=UTC

RUN apt-get update \
    && apt-get install -y --no-install-recommends tzdata ca-certificates \
       libpango-1.0-0 libpangoft2-1.0-0 libharfbuzz-subset0 libjpeg62-turbo fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 --shell /usr/sbin/nologin paper

WORKDIR /app
# Dependencies first (cached unless the lock file changes), then the project itself.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src/ ./src/
COPY README.md ./
COPY --from=web /src/src/kindle_update/webui/dist ./src/kindle_update/webui/dist
RUN uv sync --frozen --no-dev

# The paper's home: data/paper.db, data/backups, output/ and .env all live in /paper (a volume).
RUN mkdir -p /paper && chown paper:paper /paper
VOLUME /paper
USER paper
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=30s --retries=3 \
    CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=4).status == 200 else 1)"

CMD ["kindle-update", "-c", "/paper/config.yaml", "serve", "--host", "0.0.0.0", "--port", "8080"]
