# syntax=docker/dockerfile:1
# ---- the libraries ----
FROM python:3.10-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /bin/
# git: uv sync needs it to fetch llm-caller from GitHub.
RUN apt-get update && apt-get install -y --no-install-recommends git && rm -rf /var/lib/apt/lists/*
WORKDIR /app
# Compiled here, so the Pi doesn't do it at every start. Unchecked hashes keep the files the
# same from one build to the next, so the Pi doesn't download them again.
ENV UV_COMPILE_BYTECODE=1 \
    PYC_INVALIDATION_MODE=UNCHECKED_HASH
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

# ---- the app ----
FROM python:3.10-slim
# bsdtar (libarchive) unpacks CBR and CB7 comics, RAR5 included.
RUN apt-get update && apt-get install -y --no-install-recommends libarchive-tools \
    && rm -rf /var/lib/apt/lists/* \
    && python -m compileall -q --invalidation-mode unchecked-hash /usr/local/lib/python3.10
WORKDIR /app
COPY --from=build /app/.venv .venv
# The code last: it's all an ordinary push changes, so it's all the Pi downloads.
COPY . .
RUN python -m compileall -q -x '\.venv' .
ENV FLASK_ENV=production \
    FLASK_APP=app.py

EXPOSE 5001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --start-interval=1s CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/5001 && printf 'GET /healthz HTTP/1.0\\r\\n\\r\\n' >&3 && read -r _ code _ <&3 && [ \"$code\" = 200 ]"]

# Apply pending migrations, then serve. One worker with threads, to spare the Pi's memory.
CMD ["sh", "-c", ".venv/bin/flask db upgrade && exec .venv/bin/gunicorn 'app:create_app()' --bind 0.0.0.0:5001 --workers 1 --threads 8 --timeout 120 --worker-class gthread"]
