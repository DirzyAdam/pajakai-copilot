"""Unit test offline ($0) untuk PySastrawi Stemmer Indonesia, pgvector Hybrid RRF, & TTL cache."""

from __future__ import annotations

from contextlib import asynccontextmanager, contextmanager
from typing import Any
from unittest.mock import MagicMock, patch

import pytest
from pydantic import SecretStr

from src.config import Settings
from src.rag.indonesian_fts import (
    build_postgres_or_tsquery,
    normalize_indonesian_for_fts,
    stem_indonesian_word,
    tokenize_indonesian_legal,
)
from src.rag.pgvector_store import (
    clear_pgvector_result_cache,
    format_pgvector_literal,
    probe_pgvector_health,
    retrieve_legal_docs_pgvector,
)
from src.rag.vector_store import (
    embed_query_with_cache,
    reset_embedding_circuit_breaker,
    resolve_vector_store_backend,
)


class TestIndonesianFTSNormalizer:
    """Pengujian stemming Bahasa Indonesia, protected lexicon, sinonim, & OR tsquery."""

    def test_indonesian_stemmer_unifies_morphological_variants(self) -> None:
        assert stem_indonesian_word("pemotongan") == "potong"
        assert stem_indonesian_word("potongan") == "potong"
        assert stem_indonesian_word("memotong") == "potong"
        assert stem_indonesian_word("dipotong") == "potong"
        assert stem_indonesian_word("penghitungan") == "hitung"
        assert stem_indonesian_word("menghitung") == "hitung"
        assert stem_indonesian_word("ditanggung") == "tanggung"

    def test_protected_tax_tokens_and_regulation_numbers_preserved(self) -> None:
        norm = normalize_indonesian_for_fts(
            "Bagaimana cara pemotongan PPh 21 menurut PP 58/2023, PMK 168/2023, "
            "dan PMK 105/2025 untuk PTKP TK/0, TER, KLU, serta DTP?"
        )
        tokens = set(norm.split())
        for expected in (
            "potong",
            "pph",
            "21",
            "58_2023",
            "168_2023",
            "105_2025",
            "ptkp",
            "tk_0",
            "ter",
            "klu",
            "dtp",
        ):
            assert expected in tokens
        # Stopwords tanya tidak boleh lolos (mencegah AND-trap)
        for sw in ("bagaimana", "cara", "menurut", "untuk", "serta", "dan"):
            assert sw not in tokens

    def test_thr_synonym_expansion_and_safe_or_tsquery_builder(self) -> None:
        tsq = build_postgres_or_tsquery(
            "Bagaimana cara menghitung THR & bonus! (PMK 168/2023); DROP TABLE legal_chunks;--"
        )
        assert " | " in tsq
        assert "&" not in tsq
        assert ";" not in tsq
        assert "'" not in tsq
        parts = set(tsq.split(" | "))
        assert {"hitung", "thr", "tunjang", "hari", "raya", "bonus", "168_2023"}.issubset(parts)
        assert build_postgres_or_tsquery("   !!! ???   ") == ""
        assert tokenize_indonesian_legal("bagaimana cara dan di ke") == []


class TestPgvectorBackendAndHybridRRF:
    """Pengujian auto-seleksi backend pgvector, Hybrid RRF CTE, FTS-only fallback, & TTL cache."""

    def test_resolve_vector_store_backend_selection(self) -> None:
        pg_uri = SecretStr("postgresql://user:pass@ep-demo-pooler.neon.tech/neondb?sslmode=require")
        dev_no_db = Settings(_env_file=None, APP_ENV="development", DATABASE_URL=None)
        dev_with_db = Settings(_env_file=None, APP_ENV="development", DATABASE_URL=pg_uri)
        prod_no_db = Settings(_env_file=None, APP_ENV="production", DATABASE_URL=None)
        prod_with_db = Settings(_env_file=None, APP_ENV="production", DATABASE_URL=pg_uri)
        force_pg = Settings(
            _env_file=None,
            APP_ENV="development",
            DATABASE_URL=pg_uri,
            VECTOR_STORE_BACKEND="pgvector",
        )
        force_local = Settings(
            _env_file=None,
            APP_ENV="production",
            DATABASE_URL=pg_uri,
            VECTOR_STORE_BACKEND="local",
        )

        assert resolve_vector_store_backend(settings=dev_no_db) == "local"
        assert resolve_vector_store_backend(settings=dev_with_db) == "local"
        assert resolve_vector_store_backend(settings=prod_no_db) == "local"
        assert resolve_vector_store_backend(settings=prod_with_db) == "pgvector"
        assert resolve_vector_store_backend(settings=force_pg) == "pgvector"
        assert resolve_vector_store_backend(settings=force_local) == "local"

    def test_hybrid_rrf_query_ttl_cache_and_fts_only_429_fallback(self) -> None:
        clear_pgvector_result_cache()
        executed: list[tuple[str, tuple[Any, ...]]] = []

        sample_rows = [
            (
                "PMK 168/2023",
                "Batang Tubuh",
                "Pasal 16",
                16,
                "PMK Nomor 168 Tahun 2023.pdf",
                "[Regulasi: PMK 168/2023 | Pasal 16] Tunjangan hari raya digabung bruto.",
                0.0315,
            )
        ]

        class _FakeCursor:
            def __enter__(self) -> _FakeCursor:
                return self

            def __exit__(self, *_: Any) -> None:
                return None

            def execute(self, sql: str, params: tuple[Any, ...] = ()) -> None:
                executed.append((sql, params))

            def fetchall(self) -> list[tuple[Any, ...]]:
                return sample_rows

            def fetchone(self) -> tuple[int]:
                return (305,)

        class _FakeConn:
            def cursor(self) -> _FakeCursor:
                return _FakeCursor()

        class _FakePool:
            @contextmanager
            def connection(self, timeout: float = 10.0) -> Any:
                yield _FakeConn()

        pool = _FakePool()
        vec_lit = format_pgvector_literal([0.1, -0.2, 0.3])
        assert vec_lit == "[0.10000000,-0.20000000,0.30000000]"

        # 1. Panggilan pertama menembak Hybrid RRF CTE (FULL OUTER JOIN + <=> + ts_rank_cd)
        docs1 = retrieve_legal_docs_pgvector(
            "pemotongan THR bulan Maret PMK 168/2023",
            k=3,
            regulasi="PMK 168/2023",
            embed_fn=lambda _: [0.1, 0.2, 0.3],
            pool=pool,
            ttl_seconds=300.0,
        )
        assert len(docs1) == 1
        assert docs1[0]["retrieval_mode"] == "pgvector_hybrid_rrf"
        assert docs1[0]["citation"] == "[PMK 168/2023 | Pasal 16 | hlm. 16]"
        assert len(executed) == 1
        assert "FULL OUTER JOIN lexical" in executed[0][0]
        assert "embedding <=>" in executed[0][0]
        assert "to_tsquery('simple'" in executed[0][0]

        # 2. Panggilan kedua dengan kueri sama menghantam TTL cache RAM -> 0 SQL tambahan!
        docs2 = retrieve_legal_docs_pgvector(
            "  PEMOTONGAN thr bulan maret pmk 168/2023 ",
            k=3,
            regulasi="PMK 168/2023",
            embed_fn=lambda _: (_ for _ in ()).throw(AssertionError("Harusnya hit TTL cache")),
            pool=pool,
            ttl_seconds=300.0,
        )
        assert docs2[0]["citation"] == docs1[0]["citation"]
        assert len(executed) == 1

        # 3. Saat Gemini Embedding gagal (429), otomatis jatuh ke Neon FTS-only (0 error!)
        clear_pgvector_result_cache()

        def _raise_429(_: str) -> list[float]:
            raise RuntimeError("429 RESOURCE_EXHAUSTED")

        docs_fts = retrieve_legal_docs_pgvector(
            "pemotongan THR bulan Maret",
            k=3,
            embed_fn=_raise_429,
            pool=pool,
            ttl_seconds=0.0,
        )
        assert len(docs_fts) == 1
        assert docs_fts[0]["retrieval_mode"] == "pgvector_fts_only"
        assert "fts @@ to_tsquery('simple'" in executed[-1][0]
        assert "embedding <=>" not in executed[-1][0]

        # 4. Probe kesehatan pgvector mengembalikan (True, 305)
        ok, cnt = probe_pgvector_health(pool=pool)
        assert ok is True
        assert cnt == 305
        clear_pgvector_result_cache()

    async def test_health_endpoint_checks_pgvector_chunks_in_single_pool_probe(self) -> None:
        import httpx

        from src.ui.api_server import create_app

        queries: list[str] = []

        class _UnifiedCursor:
            def __init__(self, chunk_count: int) -> None:
                self._chunk_count = chunk_count
                self._last_sql = ""

            async def __aenter__(self) -> _UnifiedCursor:
                return self

            async def __aexit__(self, *_: Any) -> None:
                return None

            async def execute(self, sql: str) -> None:
                self._last_sql = sql
                queries.append(sql)

            async def fetchone(self) -> tuple[int]:
                if "legal_chunks" in self._last_sql:
                    return (self._chunk_count,)
                return (1,)

        class _UnifiedConn:
            def __init__(self, chunk_count: int) -> None:
                self._chunk_count = chunk_count

            def cursor(self) -> _UnifiedCursor:
                return _UnifiedCursor(self._chunk_count)

        class _UnifiedPool:
            def __init__(self, chunk_count: int) -> None:
                self._chunk_count = chunk_count

            @asynccontextmanager
            async def connection(self, timeout: float = 5.0) -> Any:
                yield _UnifiedConn(self._chunk_count)

        class _DummyGraph:
            pass

        from types import SimpleNamespace

        app = create_app(custom_graph=_DummyGraph(), mount_ui=False, health_cache_ttl=0.0)
        app.state.checkpointer_backend = "postgres"
        app.state.vector_store_backend = "pgvector"
        app.state.checkpointer = SimpleNamespace(conn=_UnifiedPool(305))

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            ok_resp = await client.get("/health")
            assert ok_resp.status_code == 200
            data = ok_resp.json()
            assert data["vector_store_backend"] == "pgvector"
            assert data["vector_store_ok"] is True
            assert data["vector_chunks"] == 305
            assert data["checkpointer_ok"] is True

            # Jika legal_chunks kosong (0 baris) -> wajib HTTP 503 degraded!
            app.state.checkpointer = SimpleNamespace(conn=_UnifiedPool(0))
            bad_resp = await client.get("/health")
            assert bad_resp.status_code == 503
            bad = bad_resp.json()
            assert bad["status"] == "degraded"
            assert bad["vector_store_ok"] is False
            assert bad["vector_chunks"] == 0

    def test_embed_query_cache_and_429_circuit_breaker_reset(self) -> None:
        reset_embedding_circuit_breaker()
        fake_emb = MagicMock()
        fake_emb.embed_query.return_value = [0.25, -0.5, 0.75]

        with patch("src.rag.vector_store.get_embeddings", return_value=fake_emb):
            v1 = embed_query_with_cache("tarif efektif bulanan PP 58/2023")
            v2 = embed_query_with_cache("  TARIF EFEKTIF BULANAN pp 58/2023 ")
            assert v1 == [0.25, -0.5, 0.75]
            assert v2 == v1
            assert fake_emb.embed_query.call_count == 1

            # Simulasikan 429 RESOURCE_EXHAUSTED -> circuit breaker terbuka & blokir hit baru
            fake_emb.embed_query.side_effect = RuntimeError("429 RESOURCE_EXHAUSTED")
            with pytest.raises(RuntimeError, match="429"):
                embed_query_with_cache("kueri baru pemicu 429")
            calls_after_trip = fake_emb.embed_query.call_count

            with pytest.raises(RuntimeError, match="circuit breaker"):
                embed_query_with_cache("kueri berikutnya saat cooldown")
            assert fake_emb.embed_query.call_count == calls_after_trip

        reset_embedding_circuit_breaker()
