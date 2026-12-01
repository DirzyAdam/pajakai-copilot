"""Unit test kesiapan produksi: checkpointer Neon/SQLite, /health, Docker, & MCP fast path."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
from pydantic import SecretStr

from scripts.migrate_postgres import _safe_host_label
from src.config import PROJECT_ROOT, Settings
from src.graph.workflow import resolve_checkpointer_backend
from src.ui.api_server import create_app


class TestCheckpointerSelectionAndHealthProbe:
    """Pengujian auto-seleksi backend checkpointer & probe degradasi HTTP 503 di /health."""

    def test_resolve_checkpointer_backend_selection(self) -> None:
        pg_uri = SecretStr("postgresql://user:pass@ep-demo-pooler.neon.tech/neondb?sslmode=require")
        dev_no_db = Settings(_env_file=None, APP_ENV="development", DATABASE_URL=None)
        dev_with_db = Settings(_env_file=None, APP_ENV="development", DATABASE_URL=pg_uri)
        prod_no_db = Settings(_env_file=None, APP_ENV="production", DATABASE_URL=None)
        prod_with_db = Settings(_env_file=None, APP_ENV="production", DATABASE_URL=pg_uri)

        assert resolve_checkpointer_backend(settings=dev_no_db) == "sqlite"
        assert resolve_checkpointer_backend(settings=dev_with_db) == "sqlite"
        assert resolve_checkpointer_backend(settings=prod_no_db) == "sqlite"
        assert resolve_checkpointer_backend(settings=prod_with_db) == "postgres"
        assert resolve_checkpointer_backend(use_postgres=True, settings=dev_with_db) == "postgres"
        assert resolve_checkpointer_backend(use_postgres=False, settings=prod_with_db) == "sqlite"
        assert resolve_checkpointer_backend(use_postgres=True, settings=prod_no_db) == "sqlite"

    async def test_healthz_reports_checkpointer_backend_and_degraded_on_pg_error(self) -> None:
        class _DummyGraph:
            pass

        app = create_app(custom_graph=_DummyGraph(), mount_ui=False)
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            # OpenAPI schema hanya mengekspos /health (GFE Cloud Run mereservasi /healthz)
            schema_paths = (await client.get("/openapi.json")).json()["paths"]
            assert "/health" in schema_paths
            assert "/healthz" not in schema_paths

            for path in ("/health", "/healthz"):
                ok_resp = await client.get(path)
                assert ok_resp.status_code == 200
                data = ok_resp.json()
                assert data["status"] == "ok"
                assert data["checkpointer_backend"] == "custom"
                assert data["checkpointer_ok"] is True

            # Simulasikan Postgres checkpointer terputus -> /health & /healthz wajib 503
            class _BrokenPool:
                def connection(self, timeout: float = 5.0) -> Any:
                    raise RuntimeError("Neon connection lost")

            app.state.checkpointer_backend = "postgres"
            app.state.checkpointer = SimpleNamespace(conn=_BrokenPool())
            for path in ("/health", "/healthz"):
                bad_resp = await client.get(path)
                assert bad_resp.status_code == 503
                bad_data = bad_resp.json()
                assert bad_data["status"] == "degraded"
                assert bad_data["checkpointer_backend"] == "postgres"
                assert bad_data["checkpointer_ok"] is False

    async def test_healthz_caches_postgres_probe_within_ttl(self) -> None:
        from contextlib import asynccontextmanager

        select_calls = 0

        class _CountingCursor:
            async def __aenter__(self) -> _CountingCursor:
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def execute(self, sql: str) -> None:
                nonlocal select_calls
                select_calls += 1

            async def fetchone(self) -> tuple[int]:
                return (1,)

        class _CountingConn:
            def cursor(self) -> _CountingCursor:
                return _CountingCursor()

        class _CountingPool:
            @asynccontextmanager
            async def connection(self, timeout: float = 5.0) -> Any:
                yield _CountingConn()

        class _DummyGraph:
            pass

        app = create_app(custom_graph=_DummyGraph(), mount_ui=False, health_cache_ttl=10.0)
        app.state.checkpointer_backend = "postgres"
        app.state.checkpointer = SimpleNamespace(conn=_CountingPool())

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for path in ("/health", "/healthz", "/health", "/healthz", "/health"):
                resp = await client.get(path)
                assert resp.status_code == 200
                assert resp.json()["checkpointer_ok"] is True

        # 5 hit berturut-turut dalam TTL 10 detik hanya boleh menembak SELECT 1 tepat 1 kali
        assert select_calls == 1


class TestContainerHardeningAndMigrationConfig:
    """Pengujian keamanan Dockerfile non-root, .dockerignore, Compose, Neon URI, & MCP path."""

    def test_dockerfile_non_root_dynamic_port_and_security(self) -> None:
        dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert "FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder" in dockerfile
        assert "FROM python:3.12-slim-bookworm AS runtime" in dockerfile
        assert "USER appuser" in dockerfile
        assert "chmod -R a-w /app/src /app/prompts /app/data/pajak.db" in dockerfile
        assert "chown -R appuser:appuser /app/data/runtime" in dockerfile
        assert "APP_ENV=production" in dockerfile
        assert "VECTOR_STORE_BACKEND=auto" in dockerfile
        assert "TRUST_PROXY_HEADERS=true" in dockerfile
        assert "TRUST_PROXY_HOPS=1" in dockerfile
        assert "LOCAL_CHECKPOINT_DB_PATH=/app/data/runtime/checkpoints.db" in dockerfile
        assert "${PORT:-8000}" in dockerfile
        assert "--proxy-headers" in dockerfile
        assert "exec uvicorn src.ui.api_server:app" in dockerfile
        assert "HEALTHCHECK" in dockerfile
        # Strict Zero-FAISS & Zero-Pickle production image
        assert "faiss" not in dockerfile.lower()
        assert "index.pkl" not in dockerfile
        assert "libgomp1" not in dockerfile
        assert "AIza" not in dockerfile
        assert "gsk_" not in dockerfile

    def test_dockerignore_excludes_secrets_and_non_runtime_files(self) -> None:
        ignore_text = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
        for required_entry in (
            ".env",
            ".git/",
            ".venv/",
            "data/raw_pdfs/",
            "data/legal_chunks.json",
            "data/checkpoints.db",
            "tests/",
            "evals/",
            "TO_DO_LIST/",
        ):
            assert required_entry in ignore_text

    def test_docker_compose_production_parity(self) -> None:
        compose_path: Path = PROJECT_ROOT / "docker-compose.yml"
        compose_text = compose_path.read_text(encoding="utf-8")
        assert "image: pajakai-copilot:1.0.0" in compose_text
        assert "APP_ENV: production" in compose_text
        assert 'TRUST_PROXY_HEADERS: "true"' in compose_text
        assert "mem_limit: 1g" in compose_text
        assert ":8000" in compose_text

        smoke_text = (PROJECT_ROOT / "scripts" / "smoke_test_deployment.py").read_text(
            encoding="utf-8"
        )
        assert '"--mode"' in smoke_text

    def test_migrate_postgres_safe_host_masking(self) -> None:
        secret_uri = "postgresql://neondb_owner:SuperSecretPass99@ep-cool-123.neon.tech/neondb"
        masked = _safe_host_label(secret_uri)
        assert "SuperSecretPass99" not in masked
        assert "neondb_owner" not in masked
        assert masked == "ep-cool-123.neon.tech/neondb"

    def test_public_mcp_tools_use_inprocess_non_queued_fast_path(self) -> None:
        from src.ui.gradio_app import create_gradio_blocks
        from src.ui.rate_limiter import SlidingWindowRateLimiter

        blocks = create_gradio_blocks(
            graph_getter=lambda: None,
            rate_limiter=SlidingWindowRateLimiter(),
            enable_queue=True,
        )
        public_fns = [
            fn
            for fn in blocks.fns.values()
            if getattr(fn, "api_visibility", None) == "public"
        ]
        assert sorted(fn.api_name for fn in public_fns) == [
            "cari_pasal_pph21",
            "cek_kelayakan_dtp_2026",
            "hitung_pph21_bukan_pegawai",
            "hitung_pph21_pegawai_tidak_tetap",
            "hitung_pph21_ter",
            "hitung_rekonsiliasi_desember",
        ]
        assert all(fn.queue is False for fn in public_fns)

    def test_no_obsolete_faiss_pickle_artifacts_remain_in_repository(self) -> None:
        assert not (PROJECT_ROOT / "data" / "faiss_index").exists()
        assert (PROJECT_ROOT / "data" / "legal_chunks.json").is_file()

    def test_open_checkpointer_uses_min_size_zero_for_neon_auto_suspend(self) -> None:
        workflow_src = (PROJECT_ROOT / "src" / "graph" / "workflow.py").read_text(encoding="utf-8")
        assert "min_size=0" in workflow_src
        assert "min_size=1" not in workflow_src
