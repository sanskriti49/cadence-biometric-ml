# syntax=docker/dockerfile:1
#
# Cadence API image (CPU PyTorch inference).
#
# Build context: repository ROOT, so `backend.*` and the runtime `ml.cadence`
# package import exactly as in local development. Research code is not copied.
# The model directory is mounted read-only at runtime (./models:/app/models:ro).
# .env is never copied. All configuration arrives via BBA_* variables, which
# fail closed when required secrets are missing (backend/app/config.py).

FROM python:3.14-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1 \
    UVICORN_WORKERS=2

WORKDIR /app

# libgomp1 is required by the PyTorch CPU wheel at import time (OpenMP).
# Install it before Python deps so per-file caching layers stay stable.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/*

# CPU-only PyTorch, pinned to the same CPU build the project was developed
# against. The plain PyPI `torch` wheel bundles CUDA runtimes that this stack
# does not need; the project's own venv instructions use this CPU index.
# Installed BEFORE requirements.txt so the `torch>=2.14.0` requirement is
# satisfied (2.14.0+cpu) and pip never resolves the CUDA bundle from PyPI.
RUN pip install --index-url https://download.pytorch.org/whl/cpu "torch==2.14.0+cpu"

# Remaining runtime + dev-harness dependencies from the project requirements
# (FastAPI, uvicorn, psycopg[binary], PyJWT, argon2-cffi, no Markdown :).
# Copied before the source trees so dependency layers cache independently.
COPY requirements.txt ./
RUN pip install -r requirements.txt

# Top-level packages the ASGI app imports at run time.
COPY backend ./backend
COPY ml ./ml

# Run as an unprivileged user. The models directory is a read-only mount owned
# by the host, so no write permission inside /app/models is required.
RUN useradd --create-home --uid 10001 appuser \
    && chown -R appuser:appuser /app
USER appuser

EXPOSE 8000

# Existing ASGI entrypoint; bind to 0.0.0.0 inside the container with bounded
# concurrency, keep-alive and graceful shutdown. Structured JSON access logging
# runs in RequestIdMiddleware, so uvicorn's default access log is disabled.
CMD ["sh", "-c", "exec uvicorn backend.app.main:app --host 0.0.0.0 --port 8000 --workers ${UVICORN_WORKERS:-2} --timeout-keep-alive 30 --timeout-graceful-shutdown 15 --limit-concurrency 200 --backlog 256 --no-access-log"]
