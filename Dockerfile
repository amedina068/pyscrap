# syntax=docker/dockerfile:1
# The pyscrap image (linux/amd64 only). Targets: app (the default) and test.

# The admin web app. The build writes to ../src/pyscrap/static.
FROM node:22-slim AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json web/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.13-slim-trixie AS app
LABEL org.opencontainers.image.title="pyscrap" \
      org.opencontainers.image.description="Self-hosted scraper API that accepts the ScrapingBee HTML API contract" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
COPY --from=ghcr.io/astral-sh/uv:0.13.4 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH=/app/.venv/bin:$PATH \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw
RUN useradd --create-home --uid 1000 pyscrap
WORKDIR /app

# The dependencies change less than the source, so they get their own layers.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
# Chromium and its libraries. Camoufox is a Firefox, so it needs the Firefox libraries.
RUN playwright install --with-deps chromium \
    && playwright install-deps firefox \
    && rm -rf /var/lib/apt/lists/*
# Camoufox goes to the cache of the user that runs it. The fpgen model goes to
# fpgen/data in the venv, and Camoufox writes a stamp there at each launch.
RUN install -d -o pyscrap -g pyscrap /app/.venv/lib/python3.13/site-packages/fpgen/data
USER pyscrap
RUN camoufox fetch
USER root

COPY README.md LICENSE ./
COPY src/ src/
# src/pyscrap/static is not in git. The editable install reads it from /app/src.
COPY --from=web /build/src/pyscrap/static src/pyscrap/static
RUN uv sync --frozen --no-dev \
    && install -d -m 700 -o pyscrap -g pyscrap /data

ENV PYSCRAP_HOST=0.0.0.0 \
    PYSCRAP_PORT=8080 \
    PYSCRAP_DATA_DIR=/data
USER pyscrap
VOLUME /data
EXPOSE 8080
HEALTHCHECK --start-period=60s --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PYSCRAP_PORT\"]}/health', timeout=4)"
CMD ["pyscrap"]

# The tests with the dev dependencies.
FROM app AS test
USER root
RUN uv sync --frozen
COPY tests/ tests/
USER pyscrap
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# docker build with no --target builds the last stage. It must be the app.
FROM app
