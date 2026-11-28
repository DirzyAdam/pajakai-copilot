"""Unified Neon PostgreSQL Semantic + Lexical Hybrid RAG (pgvector HNSW + tsvector GIN RRF)."""

from __future__ import annotations

import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from contextlib import suppress
from typing import Any

from src.config import get_settings
from src.rag.indonesian_fts import build_postgres_or_tsquery

logger = logging.getLogger(__name__)

RRF_K = 60.0
MUKADIMAH_RRF_PENALTY = 0.005
MAX_RESULT_CACHE_ENTRIES = 256
DEFAULT_RESULT_CACHE_TTL_SECONDS = 300.0
EXPECTED_MIN_VECTOR_CHUNKS = 300

_POOL_LOCK = threading.Lock()
_PGVECTOR_POOL: Any = None
_PGVECTOR_POOL_CONNINFO: str | None = None

_CACHE_LOCK = threading.Lock()
_RESULT_CACHE: OrderedDict[tuple[str, str | None, int], tuple[float, list[dict[str, Any]]]] = (
    OrderedDict()
)


def format_pgvector_literal(vec: list[float]) -> str:
    """Format vektor float menjadi literal pgvector SQL aman (mis. '[0.12345678,-0.04567890]')."""
    return "[" + ",".join(f"{float(v):.8f}" for v in vec) + "]"


def get_pgvector_pool(conninfo: str | None = None) -> Any:
    """Ambil/buat sync ConnectionPool ramah auto-suspend Neon (min_size=0, max_idle=240s)."""
    global _PGVECTOR_POOL, _PGVECTOR_POOL_CONNINFO

    if conninfo is None:
        settings = get_settings()
        conninfo = settings.database_url.get_secret_value().strip() if settings.database_url else ""
    if not conninfo:
        raise RuntimeError("DATABASE_URL belum dikonfigurasi untuk backend pgvector.")

    with _POOL_LOCK:
        if _PGVECTOR_POOL is not None and conninfo == _PGVECTOR_POOL_CONNINFO:
            return _PGVECTOR_POOL
        if _PGVECTOR_POOL is not None:
            with suppress(Exception):
                _PGVECTOR_POOL.close()

        from psycopg_pool import ConnectionPool

        _PGVECTOR_POOL = ConnectionPool(
            conninfo=conninfo,
            min_size=0,
            max_size=3,
            open=True,
            max_idle=240.0,
            check=ConnectionPool.check_connection,
            kwargs={"autocommit": True, "prepare_threshold": 0},
        )
        _PGVECTOR_POOL_CONNINFO = conninfo
        return _PGVECTOR_POOL


def close_pgvector_pool() -> None:
    """Tutup sync ConnectionPool pgvector secara bersih saat graceful shutdown aplikasi."""
    global _PGVECTOR_POOL, _PGVECTOR_POOL_CONNINFO
    with _POOL_LOCK:
        if _PGVECTOR_POOL is not None:
            try:
                _PGVECTOR_POOL.close()
            except Exception as exc:
                logger.warning("Gagal menutup pgvector pool (%s)", type(exc).__name__)
            _PGVECTOR_POOL = None
            _PGVECTOR_POOL_CONNINFO = None


def clear_pgvector_result_cache() -> None:
    """Bersihkan cache hasil retrieval pgvector (berguna untuk pengujian & refresh manual)."""
    with _CACHE_LOCK:
        _RESULT_CACHE.clear()


def _format_rows(rows: list[tuple[Any, ...]], retrieval_mode: str) -> list[dict[str, Any]]:
    """Ubah baris hasil kueri SQL legal_chunks menjadi kontrak dokumen sitasi standar."""
    formatted: list[dict[str, Any]] = []
    for row in rows:
        reg, section, pasal, page, source, content, score = row
        citation = f"[{reg} | {pasal} | hlm. {page}]"
        formatted.append(
            {
                "citation": citation,
                "regulasi": str(reg),
                "source": str(source),
                "section": str(section),
                "pasal_terdeteksi": str(pasal),
                "page": int(page),
                "score": round(float(score), 6),
                "retrieval_mode": retrieval_mode,
                "content": str(content),
            }
        )
    return formatted


def _query_hybrid_rrf(
    pool: Any,
    vec_literal: str,
    or_tsquery: str,
    *,
    k: int,
    regulasi: str | None,
) -> list[dict[str, Any]]:
    """Eksekusi Hybrid Search (pgvector HNSW Cosine + tsvector GIN RRF) dalam 1 SQL CTE."""
    fetch_k = max(k * 4, 20)
    sql = """
    WITH semantic AS (
        SELECT chunk_id,
               ROW_NUMBER() OVER (ORDER BY embedding <=> %s::vector ASC) AS r_sem
        FROM legal_chunks
        WHERE (%s::text IS NULL OR regulasi = %s::text)
        ORDER BY embedding <=> %s::vector ASC
        LIMIT %s
    ),
    lexical AS (
        SELECT chunk_id,
               ROW_NUMBER() OVER (
                   ORDER BY ts_rank_cd(fts, to_tsquery('simple', %s), 32) DESC
               ) AS r_lex
        FROM legal_chunks
        WHERE (%s::text IS NULL OR regulasi = %s::text)
          AND fts @@ to_tsquery('simple', %s)
        ORDER BY ts_rank_cd(fts, to_tsquery('simple', %s), 32) DESC
        LIMIT %s
    ),
    fused AS (
        SELECT COALESCE(s.chunk_id, l.chunk_id) AS chunk_id,
               COALESCE(1.0 / (%s + s.r_sem), 0.0) + COALESCE(1.0 / (%s + l.r_lex), 0.0)
                   AS rrf_score
        FROM semantic s
        FULL OUTER JOIN lexical l ON s.chunk_id = l.chunk_id
    )
    SELECT c.regulasi, c.section, c.pasal_terdeteksi, c.page, c.source, c.content,
           (f.rrf_score - CASE WHEN c.pasal_terdeteksi = 'Mukadimah' THEN %s ELSE 0.0 END)
               AS final_score
    FROM fused f
    JOIN legal_chunks c ON c.chunk_id = f.chunk_id
    ORDER BY final_score DESC
    LIMIT %s;
    """
    params = (
        vec_literal,
        regulasi,
        regulasi,
        vec_literal,
        fetch_k,
        or_tsquery,
        regulasi,
        regulasi,
        or_tsquery,
        or_tsquery,
        fetch_k,
        RRF_K,
        RRF_K,
        MUKADIMAH_RRF_PENALTY,
        k,
    )
    with pool.connection(timeout=10.0) as conn, conn.cursor() as cur:
        cur.execute(sql, params)
        rows = list(cur.fetchall())
    return _format_rows(rows, "pgvector_hybrid_rrf")


def _query_semantic_only(
    pool: Any,
    vec_literal: str,
    *,
    k: int,
    regulasi: str | None,
) -> list[dict[str, Any]]:
    """Fallback kueri pgvector HNSW Cosine murni bila token leksikal FTS kosong."""
    sql = """
    SELECT regulasi, section, pasal_terdeteksi, page, source, content,
           ((1.0 - (embedding <=> %s::vector))
            - CASE WHEN pasal_terdeteksi = 'Mukadimah' THEN 0.05 ELSE 0.0 END) AS final_score
    FROM legal_chunks
    WHERE (%s::text IS NULL OR regulasi = %s::text)
    ORDER BY embedding <=> %s::vector ASC
    LIMIT %s;
    """
    with pool.connection(timeout=10.0) as conn, conn.cursor() as cur:
        cur.execute(sql, (vec_literal, regulasi, regulasi, vec_literal, k))
        rows = list(cur.fetchall())
    return _format_rows(rows, "pgvector_semantic")


def _query_fts_only(
    pool: Any,
    or_tsquery: str,
    *,
    k: int,
    regulasi: str | None,
) -> list[dict[str, Any]]:
    """Degraded mode Postgres FTS-only (tsvector GIN) saat Embedding API kena 429/timeout."""
    sql = """
    SELECT regulasi, section, pasal_terdeteksi, page, source, content,
           (ts_rank_cd(fts, to_tsquery('simple', %s), 32)
            * CASE WHEN pasal_terdeteksi = 'Mukadimah' THEN 0.85 ELSE 1.0 END) AS final_score
    FROM legal_chunks
    WHERE (%s::text IS NULL OR regulasi = %s::text)
      AND fts @@ to_tsquery('simple', %s)
    ORDER BY final_score DESC
    LIMIT %s;
    """
    with pool.connection(timeout=10.0) as conn, conn.cursor() as cur:
        cur.execute(sql, (or_tsquery, regulasi, regulasi, or_tsquery, k))
        rows = list(cur.fetchall())
    return _format_rows(rows, "pgvector_fts_only")


def retrieve_legal_docs_pgvector(
    query: str,
    *,
    k: int = 5,
    regulasi: str | None = None,
    query_vec: list[float] | None = None,
    embed_fn: Callable[[str], list[float]] | None = None,
    pool: Any = None,
    ttl_seconds: float = DEFAULT_RESULT_CACHE_TTL_SECONDS,
) -> list[dict[str, Any]]:
    """Cari pasal regulasi di Neon Postgres (pgvector HNSW + tsvector GIN RRF + TTL cache)."""
    norm_q = " ".join((query or "").strip().lower().split())[:300]
    cache_key = (norm_q, regulasi, k)
    now = time.monotonic()

    if ttl_seconds > 0:
        with _CACHE_LOCK:
            cached = _RESULT_CACHE.get(cache_key)
            if cached is not None:
                expires_at, cached_docs = cached
                if now < expires_at:
                    _RESULT_CACHE.move_to_end(cache_key)
                    return [dict(item) for item in cached_docs]
                _RESULT_CACHE.pop(cache_key, None)

    or_tsquery = build_postgres_or_tsquery(query)
    vec = query_vec
    if vec is None and embed_fn is not None:
        try:
            vec = embed_fn(query)
        except Exception as exc:
            logger.warning(
                "Query embedding gagal (%s); beralih otomatis ke Neon Postgres FTS-only.",
                type(exc).__name__,
            )
            vec = None

    active_pool = pool if pool is not None else get_pgvector_pool()

    if vec is not None and or_tsquery:
        docs = _query_hybrid_rrf(
            active_pool,
            format_pgvector_literal(vec),
            or_tsquery,
            k=k,
            regulasi=regulasi,
        )
    elif vec is not None:
        docs = _query_semantic_only(
            active_pool,
            format_pgvector_literal(vec),
            k=k,
            regulasi=regulasi,
        )
    elif or_tsquery:
        docs = _query_fts_only(
            active_pool,
            or_tsquery,
            k=k,
            regulasi=regulasi,
        )
    else:
        docs = []

    if ttl_seconds > 0 and docs:
        with _CACHE_LOCK:
            _RESULT_CACHE[cache_key] = (now + ttl_seconds, [dict(item) for item in docs])
            _RESULT_CACHE.move_to_end(cache_key)
            while len(_RESULT_CACHE) > MAX_RESULT_CACHE_ENTRIES:
                _RESULT_CACHE.popitem(last=False)

    return docs


def upsert_legal_chunks_to_pgvector(
    chunks: list[dict[str, Any]],
    vectors: list[list[float]],
    *,
    conninfo: str | None = None,
) -> int:
    """Unggah atau perbarui batch chunk regulasi + vektor 768-dim + tsvector ke Neon Postgres."""
    if len(chunks) != len(vectors):
        raise ValueError("Jumlah chunk dan jumlah vektor embedding harus sama persis.")
    if not chunks:
        return 0

    import psycopg

    if conninfo is None:
        settings = get_settings()
        direct = (
            settings.database_direct_url.get_secret_value().strip()
            if settings.database_direct_url
            else ""
        )
        pooled = (
            settings.database_url.get_secret_value().strip() if settings.database_url else ""
        )
        conninfo = direct or pooled
    if not conninfo:
        raise RuntimeError("DATABASE_DIRECT_URL / DATABASE_URL belum dikonfigurasi.")

    rows = [
        (
            int(ch["chunk_id"]),
            str(ch["regulasi"]),
            str(ch["section"]),
            str(ch["pasal_terdeteksi"]),
            int(ch["page"]),
            str(ch["source"]),
            str(ch["content"]),
            str(ch["fts_tokens"]),
            str(ch["fts_tokens"]),
            format_pgvector_literal(vec),
        )
        for ch, vec in zip(chunks, vectors, strict=True)
    ]

    with (
        psycopg.connect(conninfo, autocommit=True, prepare_threshold=0, connect_timeout=15) as conn,
        conn.cursor() as cur,
    ):
        cur.executemany(
            """
            INSERT INTO legal_chunks (
                chunk_id, regulasi, section, pasal_terdeteksi, page,
                source, content, fts_tokens, fts, embedding, updated_at
            )
            VALUES (
                %s, %s, %s, %s, %s,
                %s, %s, %s, to_tsvector('simple', %s), %s::vector, NOW()
            )
            ON CONFLICT (chunk_id) DO UPDATE SET
                regulasi = EXCLUDED.regulasi,
                section = EXCLUDED.section,
                pasal_terdeteksi = EXCLUDED.pasal_terdeteksi,
                page = EXCLUDED.page,
                source = EXCLUDED.source,
                content = EXCLUDED.content,
                fts_tokens = EXCLUDED.fts_tokens,
                fts = EXCLUDED.fts,
                embedding = EXCLUDED.embedding,
                updated_at = NOW();
            """,
            rows,
        )
        cur.execute("SELECT COUNT(*) FROM legal_chunks;")
        total_row = cur.fetchone()
    clear_pgvector_result_cache()
    return int(total_row[0]) if total_row else 0


def probe_pgvector_health(*, pool: Any = None) -> tuple[bool, int]:
    """Periksa kesiapan tabel legal_chunks di Neon Postgres untuk endpoint GET /health."""
    try:
        active_pool = pool if pool is not None else get_pgvector_pool()
        with active_pool.connection(timeout=5.0) as conn, conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM legal_chunks;")
            row = cur.fetchone()
            count = int(row[0]) if row else 0
            return count >= EXPECTED_MIN_VECTOR_CHUNKS, count
    except Exception:
        return False, 0
