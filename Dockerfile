FROM node:24-bookworm-slim AS frontend
WORKDIR /ui
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/tsconfig.json frontend/vite.config.ts frontend/index.html ./
COPY frontend/src/ src/
RUN npm run build

FROM python:3.12-slim AS dependencies
COPY --from=ghcr.io/astral-sh/uv:0.11.17 /uv /usr/local/bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project --no-cache

FROM python:3.12-slim
WORKDIR /app
ENV HOME=/home/monitor \
    OBSERVATORY_DATA_DIR=/data \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
COPY --from=dependencies /app/.venv .venv
COPY --from=frontend /ui/dist frontend/dist
COPY observatory/*.py observatory/
ARG MONITOR_UID=1000
RUN test "$MONITOR_UID" -gt 0 && mkdir -p /data /home/monitor/.codex \
    && chown "$MONITOR_UID":1000 /data && chmod 700 /data
USER ${MONITOR_UID}:1000
EXPOSE 8765
HEALTHCHECK --interval=15s --timeout=5s --start-period=10s --retries=3 \
    CMD ["/app/.venv/bin/python", "-c", "from urllib.request import urlopen; urlopen('http://127.0.0.1:8765/', timeout=4).close()"]
CMD ["/app/.venv/bin/uvicorn", "observatory.app:create_app", "--factory", "--host", "0.0.0.0", "--port", "8765", "--no-access-log", "--no-proxy-headers"]
