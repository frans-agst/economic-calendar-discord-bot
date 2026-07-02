# syntax=docker/dockerfile:1

# ---- Base image -----------------------------------------------------------
FROM python:3.11-slim AS base

# Prevent Python from writing .pyc files and buffering stdout/stderr.
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=UTC

WORKDIR /app

# ---- Dependencies (cached layer) -----------------------------------------
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# ---- Application ----------------------------------------------------------
COPY . .

# Create a non-root user and ensure writable data dirs.
RUN useradd --create-home --uid 10001 appuser \
    && mkdir -p /app/logs /app/cache \
    && chown -R appuser:appuser /app
USER appuser

# Basic liveness: the process must be importable/configured.
HEALTHCHECK --interval=5m --timeout=15s --start-period=30s --retries=3 \
    CMD python -c "import config, fetcher, scheduler; print('ok')" || exit 1

ENTRYPOINT ["python", "app.py"]
CMD ["run"]
