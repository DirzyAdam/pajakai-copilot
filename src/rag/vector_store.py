"""Semantic RAG Retriever: memuat indeks FAISS lokal & memformat sitasi pasal resmi."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any

from langchain_community.vectorstores import FAISS

from src.config import PROJECT_ROOT, get_embeddings, get_settings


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


def retrieve_legal_docs(
    query: str,
    *,
    k: int = 5,
    regulasi: str | None = None,
    index_dir: Path | None = None,
) -> list[dict[str, Any]]:
    """Cari potongan regulasi PPh 21 paling relevan lengkap dengan metadata sitasi."""
    store = load_vector_store(str(index_dir.resolve()) if index_dir else None)
    fetch_k = max(k * 4, 12)
    results = store.similarity_search_with_score(query, k=fetch_k)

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
