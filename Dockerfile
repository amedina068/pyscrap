# syntax=docker/dockerfile:1
# The pyscrap image (linux/amd64 only). Targets: app (the default) and test.

# The admin web app. The build writes to ../src/pyscrap/static.
# Dependabot updates the digests.
FROM node:22-slim@sha256:bb1bfa8eeb0ecbb463fc52f1b689d147b73f53cc57ab6cf0d22eb27504e27070 AS web
WORKDIR /build/web
COPY web/package.json web/package-lock.json web/.npmrc ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

FROM python:3.13-slim-trixie@sha256:168d3a5d10f2152f8e8d77b6843ac82c22a846cfefeef7afdf9aa630404e82a7 AS app
LABEL org.opencontainers.image.title="pyscrap" \
      org.opencontainers.image.description="Self-hosted scraper API that accepts the ScrapingBee HTML API contract" \
      org.opencontainers.image.licenses="AGPL-3.0-only"
COPY --from=ghcr.io/astral-sh/uv:0.13.4@sha256:9f130421e930bfbdc563c00740466603f8723158e90297d07957c2294640262b /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH=/app/.venv/bin:$PATH \
    PLAYWRIGHT_BROWSERS_PATH=/opt/pw
# tini is PID 1. It reaps the browser child processes that exit.
RUN apt-get update \
    && apt-get install -y --no-install-recommends tini \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 pyscrap
WORKDIR /app

# The dependencies change less than the source, so they get their own layers.
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project
# Chromium and its libraries. Camoufox is a Firefox, so it needs the Firefox libraries.
RUN playwright install --with-deps chromium \
    && playwright install-deps firefox \
    && rm -rf /var/lib/apt/lists/*
# Camoufox goes to the cache of the user that runs it. The fpgen model goes to
# fpgen/data in the venv, and Camoufox writes a stamp there at each launch.
RUN install -d -o pyscrap -g pyscrap /app/.venv/lib/python3.13/site-packages/fpgen/data
# camoufox in uv.lock pairs with one browser build, and `camoufox fetch` installs that build.
# The check pins the build and the sha256 of its download. If a camoufox update changes
# the build, the image build stops here. Then set both values to the new build.
ARG CAMOUFOX_BUILD=158.0.1-beta.41
ARG CAMOUFOX_SHA256=3f2eb1d0451fa58e45e43e55f5e6181565069791ae60c0574f0ceb1f01341c33
USER pyscrap
RUN camoufox fetch \
    && grep -q "\"sha256\":\"$CAMOUFOX_SHA256\"" \
        /home/pyscrap/.cache/camoufox/browsers/official/"$CAMOUFOX_BUILD"-*/version.json
USER root

COPY README.md LICENSE ./
COPY src/ src/
# src/pyscrap/static is not in git. The install copies it into the venv.
COPY --from=web /build/src/pyscrap/static src/pyscrap/static
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-editable \
    && install -d -m 700 -o pyscrap -g pyscrap /data

ENV PYSCRAP_HOST=0.0.0.0 \
    PYSCRAP_PORT=8080 \
    PYSCRAP_DATA_DIR=/data
USER pyscrap
VOLUME /data
EXPOSE 8080
HEALTHCHECK --start-period=60s --interval=30s --timeout=5s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ[\"PYSCRAP_PORT\"]}/health', timeout=4)"
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["pyscrap"]

# The tests with the dev dependencies.
FROM app AS test
USER root
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-editable
COPY tests/ tests/
USER pyscrap
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# docker build with no --target builds the last stage. It must be the app.
FROM app
