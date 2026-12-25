# syntax=docker/dockerfile:1
FROM python:3.10-slim
COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

# bsdtar (libarchive) unpacks CBR and CB7 comics, RAR5 included.
# git: uv sync needs it to fetch llm-caller from GitHub.
RUN apt-get update && apt-get install -y --no-install-recommends libarchive-tools git && rm -rf /var/lib/apt/lists/*

# Set the working directory inside the container
WORKDIR /app

# Copy project metadata first to leverage Docker cache
COPY pyproject.toml uv.lock /app/

# Install Python dependencies
RUN uv sync --frozen --no-dev

# Copy the rest of the project files
COPY . /app/

# Set production environment variables
ENV FLASK_ENV=production
ENV FLASK_APP=app.py

# Expose the port that the app will run on
EXPOSE 5001
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/5001 && printf 'GET /healthz HTTP/1.0\\r\\n\\r\\n' >&3 && read -r _ code _ <&3 && [ \"$code\" = 200 ]"]

# Apply pending migrations, then serve. Straight from the virtualenv: `uv run` would
# install the dev tools on every start. One worker with threads, to spare the Pi's memory.
CMD ["sh", "-c", ".venv/bin/flask db upgrade && exec .venv/bin/gunicorn 'app:create_app()' --bind 0.0.0.0:5001 --workers 1 --threads 8 --timeout 120 --worker-class gthread"]
