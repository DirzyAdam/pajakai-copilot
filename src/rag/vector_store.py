"""Semantic RAG Retriever: FAISS lokal + query cache + fallback BM25 deterministik saat 429."""

from __future__ import annotations

import json
import logging
import math
import re
import time
from collections import Counter
from contextlib import suppress
from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_community.vectorstores import FAISS
from langchain_core.embeddings import Embeddings

from src.config import PROJECT_ROOT, get_embeddings, get_settings

logger = logging.getLogger(__name__)

# Disk-backed + in-memory query embedding cache + circuit breaker untuk 429 Google Embedding API
_CACHE_FILE = PROJECT_ROOT / "data" / "faiss_index" / "query_embed_cache.json"
_QUERY_EMBED_CACHE: dict[str, list[float]] = {}
_CACHE_LOADED: bool = False
_EMBED_CIRCUIT_OPEN_UNTIL: float = 0.0
_EMBED_COOLDOWN_SECONDS: float = 3600.0

_STOPWORDS_ID = frozenset(
    {
        "yang",
        "dan",
        "di",
        "ke",
        "dari",
        "pada",
        "untuk",
        "dengan",
        "adalah",
        "atau",
        "ini",
        "itu",
        "oleh",
        "sebagai",
        "dalam",
        "atas",
        "agar",
        "bila",
        "jika",
        "saya",
        "anda",
        "apa",
        "apakah",
        "bagaimana",
        "berapa",
        "tolong",
        "bantu",
        "hitung",
        "tidak",
        "bukan",
        "akan",
        "sudah",
        "telah",
        "harus",
        "dapat",
        "bisa",
        "juga",
        "serta",
        "secara",
        "bagi",
        "terhadap",
        "karena",
        "tentang",
        "menurut",
    }
)


class _OfflinePlaceholderEmbeddings(Embeddings):
    """Embedding placeholder agar docstore FAISS (index.pkl) dapat dibaca tanpa GOOGLE_API_KEY."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        """Tolak panggilan embed dokumen pada mode offline BM25."""
        raise RuntimeError("Embedding API tidak tersedia pada mode offline BM25.")

    def embed_query(self, text: str) -> list[float]:
        """Tolak panggilan embed kueri pada mode offline BM25."""
        raise RuntimeError("Embedding API tidak tersedia pada mode offline BM25.")


def _resolve_index_dir(index_dir: Path | None = None) -> Path:
    if index_dir is not None:
        return index_dir.resolve()
    settings = get_settings()
    path = settings.faiss_index_path
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


@lru_cache(maxsize=2)
def load_vector_store(index_dir_str: str | None = None) -> FAISS:
    """Muat indeks FAISS lokal terpercaya secara cached dengan embedding query."""
    index_dir = _resolve_index_dir(Path(index_dir_str) if index_dir_str else None)
    if not (index_dir / "index.faiss").is_file():
        raise FileNotFoundError(
            f"Indeks FAISS tidak ditemukan di {index_dir}. "
            "Jalankan `python -m src.rag.ingest_pdfs` terlebih dulu."
        )
    embeddings = get_embeddings(task_type="RETRIEVAL_QUERY")
    return FAISS.load_local(
        str(index_dir),
        embeddings,
        allow_dangerous_deserialization=True,
    )


@lru_cache(maxsize=2)
def _load_docstore_documents(index_dir_str: str | None = None) -> list[Any]:
    """Muat seluruh dokumen chunk dari index.pkl lokal tanpa membutuhkan GOOGLE_API_KEY."""
    index_dir = _resolve_index_dir(Path(index_dir_str) if index_dir_str else None)
    if not (index_dir / "index.faiss").is_file():
        raise FileNotFoundError(
            f"Indeks FAISS tidak ditemukan di {index_dir}. "
            "Jalankan `python -m src.rag.ingest_pdfs` terlebih dulu."
        )
    store = FAISS.load_local(
        str(index_dir),
        _OfflinePlaceholderEmbeddings(),
        allow_dangerous_deserialization=True,
    )
    return list(getattr(store.docstore, "_dict", {}).values())


def _tokenize_legal(text: str) -> list[str]:
    """Tokenisasi teks hukum Indonesia sambil menjaga nomor regulasi (mis. 58/2023, 168/2023)."""
    lowered = text.lower()
    raw_tokens = re.findall(r"[a-z0-9]+(?:/[0-9]+)?", lowered)
    return [tok for tok in raw_tokens if len(tok) > 1 and tok not in _STOPWORDS_ID]


@lru_cache(maxsize=2)
def _build_bm25_corpus(index_dir_str: str | None = None) -> dict[str, Any]:
    """Bangun statistik IDF/BM25 ringan di memori dari 305 chunk docstore FAISS lokal."""
    docs = _load_docstore_documents(index_dir_str)
    doc_tokens: list[list[str]] = []
    doc_tfs: list[Counter[str]] = []
    df: Counter[str] = Counter()

    for doc in docs:
        meta = doc.metadata or {}
        header = f"{meta.get('regulasi', '')} {meta.get('pasal_terdeteksi', '')}"
        tokens = _tokenize_legal(f"{header} {doc.page_content}")
        tf = Counter(tokens)
        doc_tokens.append(tokens)
        doc_tfs.append(tf)
        for term in tf:
            df[term] += 1

    n_docs = max(len(docs), 1)
    avgdl = sum(len(t) for t in doc_tokens) / n_docs
    idf = {term: math.log(1.0 + (n_docs - freq + 0.5) / (freq + 0.5)) for term, freq in df.items()}
    return {
        "docs": docs,
        "doc_tfs": doc_tfs,
        "doc_lens": [len(t) for t in doc_tokens],
        "avgdl": avgdl or 1.0,
        "idf": idf,
    }


def _bm25_fallback_search(
    query: str,
    *,
    k: int = 5,
    regulasi: str | None = None,
    index_dir_str: str | None = None,
) -> list[tuple[Any, float]]:
    """Fallback retriever BM25 lokal (<3ms, $0) saat Google Embedding API terkena 429/timeout."""
    corpus = _build_bm25_corpus(index_dir_str)
    q_tokens = _tokenize_legal(query)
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

    scored: list[tuple[float, Any]] = []
    for doc, tf, dl in zip(corpus["docs"], corpus["doc_tfs"], corpus["doc_lens"], strict=True):
        meta = doc.metadata or {}
        if regulasi and meta.get("regulasi") != regulasi:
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

        # Boost ringan jika regulasi atau pasal eksplisit cocok
        if mentioned_regs and meta.get("regulasi") in mentioned_regs:
            bm25 *= 1.25
        pasal_meta = str(meta.get("pasal_terdeteksi", "")).lower()
        if mentioned_pasals and any(p in pasal_meta for p in mentioned_pasals):
            bm25 *= 1.35
        if meta.get("pasal_terdeteksi") == "Mukadimah":
            bm25 *= 0.85

        scored.append((bm25, doc))

    scored.sort(key=lambda item: item[0], reverse=True)
    # Konversi ke pseudo-distance (lebih kecil = lebih relevan) agar konsisten dengan FAISS L2
    return [(doc, round(1.0 / (1.0 + score), 4)) for score, doc in scored[: max(k * 2, 10)]]


def _embed_query_cached(store: FAISS, query: str) -> list[float]:
    """Ambil vektor embedding dari cache lokal (disk+memori) atau panggil Google Embedding API."""
    global _CACHE_LOADED, _EMBED_CIRCUIT_OPEN_UNTIL
    if not _CACHE_LOADED:
        _CACHE_LOADED = True
        if _CACHE_FILE.is_file():
            with suppress(Exception):
                _QUERY_EMBED_CACHE.update(json.loads(_CACHE_FILE.read_text(encoding="utf-8")))

    cache_key = " ".join(query.strip().lower().split())
    cached = _QUERY_EMBED_CACHE.get(cache_key)
    if cached is not None:
        return cached

    if time.monotonic() < _EMBED_CIRCUIT_OPEN_UNTIL:
        raise RuntimeError("Embedding circuit breaker aktif (cooldown 429).")

    try:
        vec = store.embedding_function.embed_query(query)
        _QUERY_EMBED_CACHE[cache_key] = vec
        with suppress(Exception):
            _CACHE_FILE.parent.mkdir(parents=True, exist_ok=True)
            _CACHE_FILE.write_text(json.dumps(_QUERY_EMBED_CACHE), encoding="utf-8")
        return vec
    except Exception as exc:
        if "429" in str(exc) or "RESOURCE_EXHAUSTED" in str(exc):
            _EMBED_CIRCUIT_OPEN_UNTIL = time.monotonic() + _EMBED_COOLDOWN_SECONDS
            logger.warning(
                "Google Embedding API 429 RESOURCE_EXHAUSTED; mengaktifkan fallback BM25 lokal "
                "selama %.0fs.",
                _EMBED_COOLDOWN_SECONDS,
            )
        raise


def reset_embedding_circuit_breaker() -> None:
    """Reset circuit breaker embedding (berguna untuk pengujian/re-probe manual)."""
    global _EMBED_CIRCUIT_OPEN_UNTIL
    _EMBED_CIRCUIT_OPEN_UNTIL = 0.0


def retrieve_legal_docs(
    query: str,
    *,
    k: int = 5,
    regulasi: str | None = None,
    index_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Cari potongan regulasi PPh 21 paling relevan (FAISS semantic + fallback BM25 lokal)."""
    index_dir_str = str(index_dir.resolve()) if index_dir else None
    fetch_k = max(k * 4, 12)
    retrieval_mode = "faiss_semantic"

    try:
        store = load_vector_store(index_dir_str)
        query_vec = _embed_query_cached(store, query)
        results = store.similarity_search_with_score_by_vector(query_vec, k=fetch_k)
    except Exception as exc:
        logger.warning(
            "Semantic FAISS embedding gagal (%s); beralih otomatis ke fallback BM25 lokal.",
            type(exc).__name__,
        )
        retrieval_mode = "bm25_fallback"
        results = _bm25_fallback_search(
            query,
            k=k,
            regulasi=regulasi,
            index_dir_str=index_dir_str,
        )

    # Penalti ringan pada halaman Mukadimah/judul agar pasal substantif selalu unggul
    ranked: list[tuple[float, float, Any]] = []
    for doc, raw_score in results:
        meta = doc.metadata
        if regulasi and meta.get("regulasi") != regulasi:
            continue
        pasal = meta.get("pasal_terdeteksi", "-")
        penalty = 0.05 if pasal == "Mukadimah" else 0.0
        ranked.append((float(raw_score) + penalty, float(raw_score), doc))

    ranked.sort(key=lambda item: item[0])

    formatted: list[dict[str, Any]] = []
    for _, raw_score, doc in ranked[:k]:
        meta = doc.metadata
        reg = meta.get("regulasi", "Regulasi PPh 21")
        pasal = meta.get("pasal_terdeteksi", "-")
        page = meta.get("page", "-")
        citation = f"[{reg} | {pasal} | hlm. {page}]"
        formatted.append(
            {
                "citation": citation,
                "regulasi": reg,
                "source": meta.get("source", ""),
                "section": meta.get("section", ""),
                "pasal_terdeteksi": pasal,
                "page": page,
                "score": raw_score,
                "retrieval_mode": retrieval_mode,
                "content": doc.page_content,
            }
        )

    return formatted


def format_legal_context(docs: list[dict[str, Any]]) -> str:
    """Susun potongan dokumen hasil retrieval menjadi blok konteks siap pakai untuk LLM."""
    if not docs:
        return "Tidak ditemukan dokumen regulasi yang relevan pada basis pengetahuan."

    blocks = []
    for idx, doc in enumerate(docs, start=1):
        blocks.append(f"### Sumber {idx}: {doc['citation']}\n{doc['content']}")
    return "\n\n".join(blocks)
