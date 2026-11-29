# RECD server: Flask + gunicorn, SQLite on the /data volume.
FROM python:3.14-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.10 /uv /usr/local/bin/uv

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_PYTHON_DOWNLOADS=never

WORKDIR /app/server

# dependencies first, so code changes don't reinstall them
COPY server/pyproject.toml server/uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

COPY server/recd ./recd
RUN uv sync --locked --no-dev --no-editable

# the viewer: the prototype page without its sample data.js (the server builds data.js from the database)
COPY prototype/index.html prototype/app.js prototype/query.js prototype/style.css /app/web/

RUN useradd --system --uid 10001 --home-dir /app --shell /usr/sbin/nologin recd \
 && mkdir -p /data /import \
 && chown recd:recd /data

ENV PATH=/app/.venv/bin:$PATH \
    RECD_DB=/data/recd.sqlite3 \
    RECD_WEB=/app/web

USER recd
VOLUME /data
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4)"]

# init-db is a no-op once the database exists
CMD ["sh", "-c", "recd init-db && exec gunicorn --bind 0.0.0.0:8000 --workers 2 --threads 4 --access-logfile - 'recd:create_app()'"]
