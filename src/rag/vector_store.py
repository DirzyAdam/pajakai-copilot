"""Semantic & Lexical Hybrid RAG Retriever: Neon pgvector HNSW + FTS RRF & BM25 Lokal Offline."""

from __future__ import annotations

import json
import logging
import math
import re
import threading
import time
from collections import Counter, OrderedDict
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from src.config import PROJECT_ROOT, Settings, get_embeddings, get_settings
from src.rag.indonesian_fts import tokenize_indonesian_legal
from src.rag.pgvector_store import retrieve_legal_docs_pgvector

logger = logging.getLogger(__name__)

# Bounded LRU in-memory query embedding cache + circuit breaker 429 (zero disk write, zero pickle)
MAX_EMBED_CACHE_ENTRIES = 512
_EMBED_LOCK = threading.Lock()
_QUERY_EMBED_CACHE: OrderedDict[str, list[float]] = OrderedDict()
_EMBED_CIRCUIT_OPEN_UNTIL: float = 0.0
_EMBED_COOLDOWN_SECONDS: float = 3600.0


def resolve_vector_store_backend(
    *,
    backend: str | None = None,
    settings: Settings | None = None,
) -> Literal["pgvector", "local"]:
    """Tentukan backend Semantic RAG ('pgvector' di produksi + DATABASE_URL, else 'local')."""
    cfg = settings or get_settings()
    chosen = (backend or cfg.vector_store_backend or "auto").strip().lower()
    db_url = cfg.database_url.get_secret_value().strip() if cfg.database_url else ""

    if chosen == "local":
        return "local"
    if chosen == "pgvector":
        return "pgvector" if db_url else "local"
    return "pgvector" if (cfg.app_env == "production" and bool(db_url)) else "local"


def _resolve_chunks_path(chunks_path: Path | None = None) -> Path:
    if chunks_path is not None:
        return chunks_path.resolve()
    settings = get_settings()
    path = settings.legal_chunks_path
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


@lru_cache(maxsize=2)
def load_local_legal_chunks(chunks_path_str: str | None = None) -> list[dict[str, Any]]:
    """Muat 305 chunk regulasi dari data/legal_chunks.json (UTF-8 murni, 0 pickle, offline $0)."""
    target = _resolve_chunks_path(Path(chunks_path_str) if chunks_path_str else None)
    if not target.is_file():
        raise FileNotFoundError(
            f"Korpus legal lokal tidak ditemukan di {target}. "
            "Jalankan `python -m src.rag.ingest_pdfs` terlebih dulu."
        )
    payload = json.loads(target.read_text(encoding="utf-8"))
    chunks = payload.get("chunks") if isinstance(payload, dict) else payload
    if not isinstance(chunks, list):
        raise ValueError(f"Format legal_chunks.json tidak valid pada {target}.")
    return chunks


@lru_cache(maxsize=2)
def _build_local_bm25_corpus(chunks_path_str: str | None = None) -> dict[str, Any]:
    """Bangun indeks Okapi BM25 di RAM menggunakan token Bahasa Indonesia ter-stem (PySastrawi)."""
    chunks = load_local_legal_chunks(chunks_path_str)
    doc_tokens: list[list[str]] = []
    doc_tfs: list[Counter[str]] = []
    df: Counter[str] = Counter()

    for ch in chunks:
        precomputed = str(ch.get("fts_tokens") or "").strip()
        if precomputed:
            tokens = precomputed.split()
        else:
            header = f"{ch.get('regulasi', '')} {ch.get('pasal_terdeteksi', '')}"
            tokens = tokenize_indonesian_legal(f"{header} {ch.get('content', '')}")
        tf = Counter(tokens)
        doc_tokens.append(tokens)
        doc_tfs.append(tf)
        for term in tf:
            df[term] += 1

    n_docs = max(len(chunks), 1)
    avgdl = sum(len(t) for t in doc_tokens) / n_docs
    idf = {term: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()}
    return {
        "chunks": chunks,
        "doc_tfs": doc_tfs,
        "doc_lens": [len(t) for t in doc_tokens],
        "avgdl": avgdl or 1.0,
        "idf": idf,
    }


def _bm25_local_search(
    query: str,
    *,
    k: int = 5,
    regulasi: str | None = None,
    chunks_path_str: str | None = None,
) -> list[dict[str, Any]]:
    """Pencarian BM25 lokal ter-stem (<3ms, $0) untuk pengembangan lokal & CI offline."""
    corpus = _build_local_bm25_corpus(chunks_path_str)
    q_tokens = tokenize_indonesian_legal(query, expand_synonyms=True)
    if not q_tokens:
        return []

    q_lower = query.lower()
    mentioned_regs = [
        reg
        for reg, marker in (
            ("PP 58/2023", "58/2023"),
            ("PMK 168/2023", "168/2023"),
            ("PMK 105/2025", "105/2025"),
        )
        if marker in q_lower
    ]
    mentioned_pasals = set(re.findall(r"pasal\s+\d+[a-z]?", q_lower))

    k1 = 1.5
    b = 0.75
    avgdl = corpus["avgdl"]
    idf = corpus["idf"]

    scored: list[tuple[float, dict[str, Any]]] = []
    for ch, tf, dl in zip(corpus["chunks"], corpus["doc_tfs"], corpus["doc_lens"], strict=True):
        if regulasi and ch.get("regulasi") != regulasi:
            continue

        bm25 = 0.0
        for term in q_tokens:
            freq = tf.get(term, 0)
            if freq == 0:
                continue
            term_idf = idf.get(term, 0.0)
            denom = freq + k1 * (1.0 - b + b * (dl / avgdl))
            bm25 += term_idf * ((freq * (k1 + 1.0)) / denom)

        if bm25 <= 0.0:
            continue

        if mentioned_regs and ch.get("regulasi") in mentioned_regs:
            bm25 *= 1.25
        pasal_meta = str(ch.get("pasal_terdeteksi", "")).lower()
        if mentioned_pasals and any(p in pasal_meta for p in mentioned_pasals):
            bm25 *= 1.35
        if ch.get("pasal_terdeteksi") == "Mukadimah":
            bm25 *= 0.85

        scored.append((bm25, ch))

    scored.sort(key=lambda item: item[0], reverse=True)
    formatted: list[dict[str, Any]] = []
    for score, ch in scored[:k]:
        reg = str(ch.get("regulasi", "Regulasi PPh 21"))
        pasal = str(ch.get("pasal_terdeteksi", "-"))
        page = int(ch.get("page", 0))
        formatted.append(
            {
                "citation": f"[{reg} | {pasal} | hlm. {page}]",
                "regulasi": reg,
                "source": str(ch.get("source", "")),
                "section": str(ch.get("section", "")),
                "pasal_terdeteksi": pasal,
                "page": page,
                "score": round(float(score), 4),
                "retrieval_mode": "local_bm25",
                "content": str(ch.get("content", "")),
            }
        )
    return formatted


def embed_query_with_cache(query: str) -> list[float]:
    """Ambil vektor embedding 768-dim dari LRU cache berbatas (512 entri) atau Gemini API."""
    global _EMBED_CIRCUIT_OPEN_UNTIL
    cache_key = " ".join((query or "").strip().lower().split())[:300]

    with _EMBED_LOCK:
        cached = _QUERY_EMBED_CACHE.get(cache_key)
        if cached is not None:
            _QUERY_EMBED_CACHE.move_to_end(cache_key)
            return list(cached)
        if time.monotonic() < _EMBED_CIRCUIT_OPEN_UNTIL:
            raise RuntimeError("Embedding circuit breaker aktif (cooldown 429).")

    try:
        embeddings = get_embeddings(task_type="RETRIEVAL_QUERY")
        vec = [float(x) for x in embeddings.embed_query(query)]
    except Exception as exc:
        if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc):
            with _EMBED_LOCK:
                _EMBED_CIRCUIT_OPEN_UNTIL = time.monotonic() + _EMBED_COOLDOWN_SECONDS
            logger.warning(
                "Google Embedding API 429 RESOURCE_EXHAUSTED; circuit breaker aktif selama %.0fs.",
                _EMBED_COOLDOWN_SECONDS,
            )
        raise

    with _EMBED_LOCK:
        _QUERY_EMBED_CACHE[cache_key] = vec
        _QUERY_EMBED_CACHE.move_to_end(cache_key)
        while len(_QUERY_EMBED_CACHE) > MAX_EMBED_CACHE_ENTRIES:
            _QUERY_EMBED_CACHE.popitem(last=False)
    return list(vec)


def reset_embedding_circuit_breaker() -> None:
    """Reset circuit breaker & cache embedding kueri (berguna untuk pengujian/re-probe manual)."""
    global _EMBED_CIRCUIT_OPEN_UNTIL
    with _EMBED_LOCK:
        _EMBED_CIRCUIT_OPEN_UNTIL = 0.0
        _QUERY_EMBED_CACHE.clear()


def retrieve_legal_docs(
    query: str,
    *,
    k: int = 5,
    regulasi: str | None = None,
    chunks_path: Path | None = None,
    backend: str | None = None,
) -> list[dict[str, Any]]:
    """Cari potongan regulasi PPh 21 paling relevan (Neon pgvector Hybrid RRF atau BM25 lokal)."""
    if chunks_path is not None:
        return _bm25_local_search(
            query,
            k=k,
            regulasi=regulasi,
            chunks_path_str=str(chunks_path.resolve()),
        )

    active_backend = resolve_vector_store_backend(backend=backend)
    if active_backend == "pgvector":
        return retrieve_legal_docs_pgvector(
            query,
            k=k,
            regulasi=regulasi,
            embed_fn=embed_query_with_cache,
        )

    return _bm25_local_search(query, k=k, regulasi=regulasi)


def format_legal_context(docs: list[dict[str, Any]]) -> str:
    """Susun potongan dokumen hasil retrieval menjadi blok konteks siap pakai untuk LLM."""
    if not docs:
        return "Tidak ditemukan dokumen regulasi yang relevan pada basis pengetahuan."

    blocks = []
    for idx, doc in enumerate(docs, start=1):
        blocks.append(f"### Sumber {idx}: {doc['citation']}\n{doc['content']}")
    return "\n\n".join(blocks)
