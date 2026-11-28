# syntax=docker/dockerfile:1

# ==============================================================================
# Stage 1: Builder — Instalasi dependensi produksi terkunci (uv.lock, --no-dev)
# ==============================================================================
FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0

WORKDIR /app

COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project

# ==============================================================================
# Stage 2: Runtime Non-Root & Read-Only Artifacts — python:3.12-slim + appuser
# ==============================================================================
FROM python:3.12-slim-bookworm AS runtime

# Kontainer ramping bebas ekstensi C++ pencarian lokal maupun deserialisasi pickle
RUN useradd --create-home --uid 1000 --shell /bin/bash appuser

WORKDIR /app

# Salin virtual environment terisolasi hasil Stage 1 (read-only bagi appuser)
COPY --from=builder /app/.venv /app/.venv

# Salin kode aplikasi, prompt modular 7 bagian, & database tarif SQLite read-only (94 KB)
# Semantic RAG & LangGraph Checkpointer dilayani penuh oleh Unified Neon Postgres (pgvector + FTS)
COPY src/ ./src/
COPY prompts/ ./prompts/
COPY data/pajak.db ./data/pajak.db

# Kunci izin baca-saja untuk seluruh artefak statis; sediakan direktori runtime terpisah untuk appuser
RUN chmod -R a-w /app/src /app/prompts /app/data/pajak.db \
    && mkdir -p /app/data/runtime \
    && chown -R appuser:appuser /app/data/runtime

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production \
    VECTOR_STORE_BACKEND=auto \
    TRUST_PROXY_HEADERS=true \
    TRUST_PROXY_HOPS=1 \
    LOCAL_CHECKPOINT_DB_PATH=/app/data/runtime/checkpoints.db \
    PORT=8000

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/health', timeout=3)" || exit 1

# Gunakan exec agar PID 1 adalah uvicorn (menerima SIGTERM untuk menutup pool Neon secara bersih)
CMD ["sh", "-c", "exec uvicorn src.ui.api_server:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
