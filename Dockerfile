# syntax=docker/dockerfile:1

# ---- web client -> /web/dist (arch-independent, so built on the build host's arch) ----
FROM --platform=$BUILDPLATFORM node:24-alpine AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# ---- python dependencies -> /app/server/.venv ----
FROM python:3.12-slim AS deps
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never UV_PYTHON=/usr/local/bin/python3
WORKDIR /app/server
COPY server/pyproject.toml server/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ---- runtime ----
FROM python:3.12-slim
RUN useradd --uid 1000 --no-create-home app
WORKDIR /app/server
COPY --from=deps /app/server/.venv .venv
COPY server/*.py server/scenarios.json ./
COPY server/lessons lessons
COPY --from=web /web/dist /app/web/dist
# State (per-user progress, TTS audio cache) lives on a volume at /data.
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 \
    HOST=0.0.0.0 PORT=8000 FORWARDED_ALLOW_IPS=* \
    DATA_DIR=/data TTS_CACHE_DIR=/data/tts-cache
USER 1000
EXPOSE 8000
CMD [".venv/bin/python", "main.py"]
