"""Skrip migrasi idempoten untuk membentuk tabel checkpointer LangGraph & pgvector di Neon."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.config import get_settings  # noqa: E402
from src.graph.workflow import _build_checkpoint_serde  # noqa: E402

EXPECTED_LANGGRAPH_TABLES: tuple[str, ...] = (
    "checkpoint_blobs",
    "checkpoint_migrations",
    "checkpoint_writes",
    "checkpoints",
)

EXPECTED_NEON_TABLES: tuple[str, ...] = (
    *EXPECTED_LANGGRAPH_TABLES,
    "legal_chunks",
)

PGVECTOR_SCHEMA_STATEMENTS: tuple[str, ...] = (
    "CREATE EXTENSION IF NOT EXISTS vector;",
    """
    CREATE TABLE IF NOT EXISTS legal_chunks (
        chunk_id         INT PRIMARY KEY,
        regulasi         TEXT NOT NULL,
        section          TEXT NOT NULL,
        pasal_terdeteksi TEXT NOT NULL,
        page             INT NOT NULL,
        source           TEXT NOT NULL,
        content          TEXT NOT NULL,
        fts_tokens       TEXT NOT NULL,
        fts              tsvector NOT NULL,
        embedding        vector(768) NOT NULL,
        updated_at       TIMESTAMPTZ NOT NULL DEFAULT NOW()
    );
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_legal_chunks_hnsw
        ON legal_chunks USING hnsw (embedding vector_cosine_ops);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_legal_chunks_fts
        ON legal_chunks USING gin (fts);
    """,
    """
    CREATE INDEX IF NOT EXISTS idx_legal_chunks_regulasi
        ON legal_chunks (regulasi);
    """,
)


def _resolve_migration_conninfo() -> tuple[str, str]:
    """Pilih DATABASE_DIRECT_URL (non-pooled) untuk DDL; fallback aman ke DATABASE_URL."""
    settings = get_settings()
    direct = (
        settings.database_direct_url.get_secret_value().strip()
        if settings.database_direct_url
        else ""
    )
    if direct:
        return direct, "DATABASE_DIRECT_URL"
    pooled = settings.database_url.get_secret_value().strip() if settings.database_url else ""
    if pooled:
        return pooled, "DATABASE_URL (fallback)"
    raise RuntimeError(
        "DATABASE_DIRECT_URL maupun DATABASE_URL belum dikonfigurasi pada .env / environment."
    )


def _safe_host_label(conninfo: str) -> str:
    """Ambil hostname saja untuk logging tanpa pernah membocorkan kredensial database."""
    parsed = urlparse(conninfo)
    host = parsed.hostname or "<unknown-host>"
    db = (parsed.path or "").lstrip("/") or "<default-db>"
    return f"{host}/{db}"


async def run_postgres_migration(*, dry_run: bool = False) -> list[str]:
    """Jalankan setup checkpointer LangGraph + ekstensi pgvector & tabel legal_chunks di Neon."""
    conninfo, source_name = _resolve_migration_conninfo()
    target_label = _safe_host_label(conninfo)
    print(f"[INFO] Sumber koneksi : {source_name} ({target_label})", flush=True)

    if dry_run:
        print("[PASS] Dry-run selesai (konfigurasi URI Neon valid; tanpa koneksi jaringan).")
        return list(EXPECTED_NEON_TABLES)

    import psycopg
    from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

    async with await psycopg.AsyncConnection.connect(
        conninfo,
        autocommit=True,
        prepare_threshold=0,
        connect_timeout=15,
    ) as conn:
        saver = AsyncPostgresSaver(conn, serde=_build_checkpoint_serde())
        await saver.setup()

        async with conn.cursor() as cur:
            for ddl in PGVECTOR_SCHEMA_STATEMENTS:
                await cur.execute(ddl)

            await cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector';")
            ext_row = await cur.fetchone()
            if not ext_row:
                raise RuntimeError("Ekstensi PostgreSQL 'vector' (pgvector) gagal diaktifkan.")
            vec_version = str(ext_row[0])

            await cur.execute(
                """
                SELECT table_name
                FROM information_schema.tables
                WHERE table_schema = 'public'
                  AND table_name = ANY(%s)
                ORDER BY table_name ASC;
                """,
                (list(EXPECTED_NEON_TABLES),),
            )
            found = [str(row[0]) for row in await cur.fetchall()]

    missing = sorted(set(EXPECTED_NEON_TABLES) - set(found))
    if missing:
        raise RuntimeError(f"Tabel Neon belum lengkap setelah migrasi: hilang {missing}")

    print(
        f"[PASS] Migrasi Neon Postgres berhasil! pgvector=v{vec_version}, "
        f"tabel terverifikasi: {found}",
        flush=True,
    )
    return found


def main() -> int:
    """Entrypoint CLI untuk migrasi skema checkpointer & pgvector ke Neon Free Postgres."""
    parser = argparse.ArgumentParser(
        description="Migrasi skema checkpointer LangGraph & pgvector ke Neon Free Postgres"
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Validasi konfigurasi DATABASE_DIRECT_URL tanpa membuka koneksi jaringan",
    )
    args = parser.parse_args()

    # Psycopg async pada Windows membutuhkan SelectorEventLoop (bukan ProactorEventLoop)
    if sys.platform == "win32":
        asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

    try:
        asyncio.run(run_postgres_migration(dry_run=args.dry_run))
    except Exception as exc:
        print(f"[FAIL] Migrasi Neon Postgres gagal: {exc}", flush=True)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
