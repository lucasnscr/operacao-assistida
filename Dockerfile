FROM ghcr.io/astral-sh/uv:0.13.0 AS uv
FROM python:3.13.18-slim-bookworm
COPY --from=uv /uv /usr/local/bin/uv
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev
COPY operacao ./operacao
USER 65534:65534
