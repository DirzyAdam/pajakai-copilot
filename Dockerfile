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

# libgomp1 dibutuhkan oleh ekstensi C++ faiss-cpu pada Debian slim
RUN apt-get update \
    && apt-get install -y --no-install-recommends libgomp1 \
    && rm -rf /var/lib/apt/lists/* \
    && useradd --create-home --uid 1000 --shell /bin/bash appuser

WORKDIR /app

# Salin virtual environment terisolasi hasil Stage 1 (read-only bagi appuser)
COPY --from=builder /app/.venv /app/.venv

# Salin kode aplikasi, prompt modular 7 bagian, & artefak RAG runtime (~1.3 MB)
# Dimiliki oleh root:root & dikunci read-only agar appuser tidak dapat memodifikasi kode,
# tabel regulasi pajak.db, maupun berkas pickle FAISS (mitigasi CWE-502 & tamper-resistance).
COPY src/ ./src/
COPY prompts/ ./prompts/
COPY data/pajak.db ./data/pajak.db
COPY data/faiss_index/index.faiss ./data/faiss_index/index.faiss
COPY data/faiss_index/index.pkl ./data/faiss_index/index.pkl
COPY data/faiss_index/manifest.json ./data/faiss_index/manifest.json

# Kunci izin baca-saja untuk seluruh artefak statis; sediakan direktori runtime terpisah untuk appuser
RUN chmod -R a-w /app/src /app/prompts /app/data/pajak.db /app/data/faiss_index \
    && mkdir -p /app/data/runtime \
    && chown -R appuser:appuser /app/data/runtime

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    APP_ENV=production \
    TRUST_PROXY_HEADERS=true \
    TRUST_PROXY_HOPS=1 \
    LOCAL_CHECKPOINT_DB_PATH=/app/data/runtime/checkpoints.db \
    PORT=8000

USER appuser

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import os, urllib.request; urllib.request.urlopen(f'http://127.0.0.1:{os.environ.get(\"PORT\", \"8000\")}/healthz', timeout=3)" || exit 1

# Gunakan exec agar PID 1 adalah uvicorn (menerima SIGTERM untuk menutup pool Neon secara bersih)
CMD ["sh", "-c", "exec uvicorn src.ui.api_server:app --host 0.0.0.0 --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'"]
