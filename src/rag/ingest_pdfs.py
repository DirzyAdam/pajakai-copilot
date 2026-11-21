"""Pipeline Semantic RAG: load 3 PDF regulasi, normalisasi OCR, chunking 1000/200 -> FAISS."""

from __future__ import annotations

import argparse
import json
import re
import time
from dataclasses import dataclass

import pymupdf
from langchain_community.vectorstores import FAISS
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from tenacity import retry, stop_after_attempt, wait_exponential

from src.config import PROJECT_ROOT, get_embeddings, get_settings

RAW_PDF_DIR = PROJECT_ROOT / "data" / "raw_pdfs"


@dataclass(frozen=True)
class PDFSourceSpec:
    filename: str
    regulasi: str
    max_pasal: int
    page_ranges: tuple[tuple[int, int, str], ...]  # (start_1based, end_1based_inclusive, section)
    apply_ocr_cleanup: bool = False


# Lampiran tabel angka TER (PP 58/2023 hlm 11-25) dan daftar 133 KLU (PMK 105/2025 hlm 9-37)
# dipindahkan 100% ke SQLite (data/pajak.db) agar Semantic RAG fokus pada teks pasal & penjelasan.
PDF_SPECS: tuple[PDFSourceSpec, ...] = (
    PDFSourceSpec(
        filename="PP Nomor 58 Tahun 2023.pdf",
        regulasi="PP 58/2023",
        max_pasal=5,
        page_ranges=(
            (1, 6, "Batang Tubuh"),
            (7, 10, "Penjelasan"),
        ),
        apply_ocr_cleanup=True,
    ),
    PDFSourceSpec(
        filename="PMK Nomor 168 Tahun 2023.pdf",
        regulasi="PMK 168/2023",
        max_pasal=25,
        page_ranges=(
            (1, 24, "Batang Tubuh"),
            (25, 69, "Lampiran"),
        ),
        apply_ocr_cleanup=False,
    ),
    PDFSourceSpec(
        filename="PMK Nomor 105 Tahun 2025.pdf",
        regulasi="PMK 105/2025",
        max_pasal=9,
        page_ranges=(
            (1, 8, "Batang Tubuh"),
            (38, 43, "Lampiran Contoh Penghitungan"),
        ),
        apply_ocr_cleanup=False,
    ),
)

# Pola heading pasal di awal baris (membedakan judul "Pasal 5" dari rujukan tengah kalimat)
PASAL_HEADING_RE = re.compile(r"(?m)^\s*(Pasal\s+(\d+)[A-Za-z]?)\s*$")


def extract_valid_pasal_headings(text: str, max_pasal: int) -> list[str]:
    """Ekstrak heading Pasal sah (menghindari false-positive line-wrap 'PPh\\nPasal 21')."""
    valid: list[str] = []
    for full_match, num_str in PASAL_HEADING_RE.findall(text):
        if 1 <= int(num_str) <= max_pasal:
            valid.append(re.sub(r"\s+", " ", full_match).strip())
    return valid


def clean_pp58_ocr_text(text: str) -> str:
    """Perbaiki artefak OCR umum pada Batang Tubuh & Penjelasan PP Nomor 58 Tahun 2023."""
    replacements = [
        (r"\bPRESTDEN\b", "PRESIDEN"),
        (r"\bNEFUBLIK\b", "REPUBLIK"),
        (r"\bPENGHASII[.,]AN\b", "PENGHASILAN"),
        (r"\bPA[.,']AK\b", "PAJAK"),
        (r"\bPASAL\s+2[Tl1I]\b", "PASAL 21"),
        (r"\bPasal\s+2[TlI]\b", "Pasal 21"),
        (r"\bPasal\s+[LlI]7\b", "Pasal 17"),
        (r"\b2O2[lI1]\b", "2021"),
        (r"\b2O23\b", "2023"),
        (r"\b2O24\b", "2024"),
        (r"(?<=\d)O(?=\d)", "0"),
        (r"(?<=\d)o/o\b", "%"),
        (r"(?<=\d)0/o\b", "%"),
    ]
    cleaned = text
    for pattern, repl in replacements:
        cleaned = re.sub(pattern, repl, cleaned)
    return cleaned


def normalize_page_text(text: str, *, apply_ocr_cleanup: bool = False) -> str:
    """Rapikan spasi berlebih dan nomor halaman berdiri sendiri agar chunk lebih bersih."""
    if apply_ocr_cleanup:
        text = clean_pp58_ocr_text(text)
    # Hapus nomor halaman model "- 4 -" atau "-4-" dan kode SK di footer
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"[-_]\s*\d+\s*[-_]", stripped):
            continue
        if stripped.startswith("SK No "):
            continue
        lines.append(line.rstrip())
    normalized = "\n".join(lines)
    normalized = re.sub(r"\n{3,}", "\n\n", normalized)
    return normalized.strip()


def load_curated_pdf_pages() -> list[Document]:
    """Muat halaman terkurasi dari ketiga PDF lengkap dengan metadata pasal & halaman."""
    docs: list[Document] = []

    for spec in PDF_SPECS:
        pdf_path = RAW_PDF_DIR / spec.filename
        if not pdf_path.is_file():
            raise FileNotFoundError(f"PDF regulasi tidak ditemukan: {pdf_path}")

        pdf_doc = pymupdf.open(pdf_path)
        current_pasal = "Mukadimah"
        try:
            for start_page, end_page, section in spec.page_ranges:
                if section.startswith("Lampiran"):
                    current_pasal = section
                elif section == "Penjelasan":
                    current_pasal = "Penjelasan Umum"

                for page_num in range(start_page, min(end_page, len(pdf_doc)) + 1):
                    raw_text = pdf_doc[page_num - 1].get_text()
                    text = normalize_page_text(raw_text, apply_ocr_cleanup=spec.apply_ocr_cleanup)
                    if not text:
                        continue

                    is_lampiran = section.startswith("Lampiran")
                    found_pasals = (
                        [] if is_lampiran else extract_valid_pasal_headings(text, spec.max_pasal)
                    )
                    if found_pasals:
                        page_pasal = (
                            found_pasals[0]
                            if len(found_pasals) == 1
                            else f"{found_pasals[0]} - {found_pasals[-1]}"
                        )
                        current_pasal = found_pasals[-1]
                    else:
                        page_pasal = current_pasal

                    docs.append(
                        Document(
                            page_content=text,
                            metadata={
                                "source": spec.filename,
                                "regulasi": spec.regulasi,
                                "max_pasal": spec.max_pasal,
                                "page": page_num,
                                "section": section,
                                "pasal_terdeteksi": page_pasal,
                            },
                        )
                    )
        finally:
            pdf_doc.close()

    return docs


def split_legal_documents(page_docs: list[Document]) -> list[Document]:
    """Pecah dokumen per halaman menjadi chunk 1000/200 dengan menghormati batas Pasal/BAB."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
        separators=["\nPasal ", "\nBAB ", "\n\n", "\n", " "],
    )
    chunks = splitter.split_documents(page_docs)

    # Perhalus pasal_terdeteksi di tingkat chunk bila chunk memuat heading Pasal sah
    for idx, chunk in enumerate(chunks):
        section = chunk.metadata.get("section", "")
        max_pasal = int(chunk.metadata.pop("max_pasal", 0))
        if not section.startswith("Lampiran") and max_pasal > 0:
            found = extract_valid_pasal_headings(chunk.page_content, max_pasal)
            if found:
                chunk.metadata["pasal_terdeteksi"] = found[0]
        chunk.metadata["chunk_id"] = idx

    return chunks


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=2, min=2, max=30), reraise=True)
def _embed_batch_create(batch: list[Document], embeddings) -> FAISS:
    return FAISS.from_documents(batch, embeddings)


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=2, min=2, max=30), reraise=True)
def _embed_batch_add(vectorstore: FAISS, batch: list[Document]) -> None:
    vectorstore.add_documents(batch)


def build_faiss_index(
    *,
    batch_size: int = 40,
    pause_seconds: float = 0.5,
    dry_run: bool = False,
) -> dict:
    """Jalankan pipeline penuh PDF -> Chunk -> Embedding Gemini -> data/faiss_index/."""
    settings = get_settings()
    page_docs = load_curated_pdf_pages()
    chunks = split_legal_documents(page_docs)

    per_regulasi: dict[str, int] = {}
    for ch in chunks:
        reg = ch.metadata["regulasi"]
        per_regulasi[reg] = per_regulasi.get(reg, 0) + 1

    manifest = {
        "total_pages_indexed": len(page_docs),
        "total_chunks": len(chunks),
        "chunks_per_regulasi": per_regulasi,
        "chunk_size": 1000,
        "chunk_overlap": 200,
        "embedding_model": settings.embedding_model,
        "embedding_dimensions": settings.embedding_dimensions,
    }

    if dry_run:
        return manifest

    embeddings = get_embeddings(task_type="RETRIEVAL_DOCUMENT", settings=settings)
    vectorstore: FAISS | None = None

    total_batches = (len(chunks) + batch_size - 1) // batch_size
    for batch_idx in range(total_batches):
        start = batch_idx * batch_size
        batch = chunks[start : start + batch_size]
        if vectorstore is None:
            vectorstore = _embed_batch_create(batch, embeddings)
        else:
            _embed_batch_add(vectorstore, batch)
        print(
            f"  [Batch {batch_idx + 1}/{total_batches}] "
            f"Indexed {min(start + batch_size, len(chunks))}/{len(chunks)} chunks..."
        )
        if batch_idx + 1 < total_batches and pause_seconds > 0:
            time.sleep(pause_seconds)

    if vectorstore is None:
        raise RuntimeError("Tidak ada chunk dokumen yang berhasil diindeks.")

    index_dir = PROJECT_ROOT / settings.faiss_index_path
    index_dir.mkdir(parents=True, exist_ok=True)
    vectorstore.save_local(str(index_dir))
    (index_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description="Bangun indeks FAISS Semantic RAG PajakAI Copilot")
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Uji ekstraksi & chunking tanpa memanggil API embedding maupun menulis FAISS",
    )
    parser.add_argument("--batch-size", type=int, default=40)
    args = parser.parse_args()

    manifest = build_faiss_index(batch_size=args.batch_size, dry_run=args.dry_run)
    mode = "DRY-RUN" if args.dry_run else "SELESAI"
    print(f"\n[{mode}] Ringkasan Pipeline Semantic RAG:")
    print(json.dumps(manifest, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
