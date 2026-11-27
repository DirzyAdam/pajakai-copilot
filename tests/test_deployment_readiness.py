"""Unit test kesiapan produksi: checkpointer Neon/SQLite, /healthz, Docker, & MCP fast path."""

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
    """Pengujian auto-seleksi backend checkpointer & probe degradasi HTTP 503 di /healthz."""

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
            ok_resp = await client.get("/healthz")
            assert ok_resp.status_code == 200
            data = ok_resp.json()
            assert data["status"] == "ok"
            assert data["checkpointer_backend"] == "custom"
            assert data["checkpointer_ok"] is True

            # Simulasikan Postgres checkpointer terputus -> /healthz wajib mengembalikan 503
            class _BrokenPool:
                def connection(self, timeout: float = 5.0) -> Any:
                    raise RuntimeError("Neon connection lost")

            app.state.checkpointer_backend = "postgres"
            app.state.checkpointer = SimpleNamespace(conn=_BrokenPool())
            bad_resp = await client.get("/healthz")
            assert bad_resp.status_code == 503
            bad_data = bad_resp.json()
            assert bad_data["status"] == "degraded"
            assert bad_data["checkpointer_backend"] == "postgres"
            assert bad_data["checkpointer_ok"] is False


class TestContainerHardeningAndMigrationConfig:
    """Pengujian keamanan Dockerfile non-root, .dockerignore, Compose, Neon URI, & MCP path."""

    def test_dockerfile_non_root_dynamic_port_and_security(self) -> None:
        dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
        assert "FROM ghcr.io/astral-sh/uv:python3.12-bookworm-slim AS builder" in dockerfile
        assert "FROM python:3.12-slim-bookworm AS runtime" in dockerfile
        assert "libgomp1" in dockerfile
        assert "USER appuser" in dockerfile
        assert "--chown=appuser:appuser" in dockerfile
        assert "APP_ENV=production" in dockerfile
        assert "TRUST_PROXY_HEADERS=true" in dockerfile
        assert "${PORT:-8000}" in dockerfile
        assert "--proxy-headers" in dockerfile
        assert "exec uvicorn src.ui.api_server:app" in dockerfile
        assert "HEALTHCHECK" in dockerfile
        assert "AIza" not in dockerfile
        assert "gsk_" not in dockerfile

    def test_dockerignore_excludes_secrets_and_non_runtime_files(self) -> None:
        ignore_text = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
        for required_entry in (
            ".env",
            ".git/",
            ".venv/",
            "data/raw_pdfs/",
            "data/checkpoints.db",
            "data/faiss_index/query_embed_cache.json",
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
            "hitung_pph21_ter",
            "hitung_rekonsiliasi_desember",
        ]
        assert all(fn.queue is False for fn in public_fns)
