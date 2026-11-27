"""Pipeline Semantic RAG: load 3 PDF regulasi, normalisasi OCR, chunking 1000/200 -> FAISS."""

from __future__ import annotations

import argparse
import hashlib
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
    """Spesifikasi sumber PDF regulasi, rentang halaman, dan batas pasal untuk indexing FAISS."""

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
PASAL_LINE_RE = re.compile(r"^\s*Pasal\s+(\d+)\s*$")

# Frasa akhiran baris sebelumnya (non-ALL-CAPS) yang menandakan "Pasal 21" adalah rujukan
PREV_LINE_REF_ENDINGS = (
    "pajak penghasilan",
    "pph",
    "sebagaimana dimaksud dalam",
    "dimaksud dalam",
)

MIN_CHUNK_CHARS = 80


def extract_monotonic_pasal_headings(
    text: str,
    *,
    max_pasal: int,
    last_pasal_num: int,
    strict_sequential: bool,
) -> tuple[list[int], int]:
    """Ekstrak heading Pasal sah secara monoton untuk mencegah false-positive 'PPh\\nPasal 21'."""
    found: list[int] = []
    prev_non_empty = ""
    current_max = last_pasal_num

    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = PASAL_LINE_RE.match(line)
        if match:
            num = int(match.group(1))
            prev_lower = prev_non_empty.lower().rstrip(".,;:")
            is_bab_title = prev_non_empty.isupper()
            is_reference = (not is_bab_title) and any(
                prev_lower.endswith(end) for end in PREV_LINE_REF_ENDINGS
            )
            if not is_reference and 1 <= num <= max_pasal:
                is_valid_step = (
                    (num == current_max + 1) if strict_sequential else (num > current_max)
                )
                if is_valid_step:
                    found.append(num)
                    current_max = num
        prev_non_empty = line

    return found, current_max


def clean_pp58_ocr_text(text: str) -> str:
    """Perbaiki artefak OCR umum pada Batang Tubuh & Penjelasan PP Nomor 58 Tahun 2023."""
    replacements = [
        (r"\b(?:PRESTDEN|PNESIDEN|FRESIDEN|PRES!DEN)\b", "PRESIDEN"),
        (r"\b(?:NEFUBLIK|NEPUBLIK|NEPIIBUT|REPUEUK|REPLIBLIK|REFUBUK)\b", "REPUBLIK"),
        (r"\b(?:TNDONESIA|INOONESIA|TNDONEISIA|INDONESTA)\b", "INDONESIA"),
        (r"\bPENGHASII[.,']+AN\b", "PENGHASILAN"),
        (r"\bPA[.,']+AK\b", "PAJAK"),
        (r"\bPEKER[.,']+AAN\b", "PEKERJAAN"),
        (r"\badalalr\b", "adalah"),
        (r"\bPASAL\s+2[Tl1I]\b", "PASAL 21"),
        (r"\bPasal\s+2[TlI]\b", "Pasal 21"),
        (r"\bPasal\s+[LlI]7\b", "Pasal 17"),
        (r"\b2O2[lI1]\b", "2021"),
        (r"\b2O23\b", "2023"),
        (r"\b2O24\b", "2024"),
        (r"Rp(\d)O", r"Rp\g<1>0"),
        (r"(?<=\d)[Oo](?=[0-9Oo.,])", "0"),
        (r"(?<=[0-9.,])[Oo](?=\d|[.,]00|\b)", "0"),
        (r"(?<=\d)\s*[o0O]/o\b", "%"),
        (r"\b[o0O]/o\b", "%"),
    ]
    cleaned = text
    for pattern, repl in replacements:
        cleaned = re.sub(pattern, repl, cleaned)
    return cleaned


def normalize_page_text(text: str, *, apply_ocr_cleanup: bool = False) -> str:
    """Rapikan spasi berlebih, nomor halaman berdiri sendiri, dan header OCR rusak."""
    if apply_ocr_cleanup:
        text = clean_pp58_ocr_text(text)
    lines = []
    for line in text.splitlines():
        stripped = line.strip()
        if re.fullmatch(r"[-_]\s*\d+\s*[-_]?", stripped) or re.fullmatch(r"\d+\s*-", stripped):
            continue
        if stripped.startswith("SK No "):
            continue
        if apply_ocr_cleanup and stripped in {"INDO", "mtrEIEI!N", "BUK I", "I"}:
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
        try:
            for start_page, end_page, section in spec.page_ranges:
                is_lampiran = section.startswith("Lampiran")
                is_penjelasan = section == "Penjelasan"
                prefix = "Penjelasan " if is_penjelasan else ""
                current_pasal = (
                    section
                    if is_lampiran
                    else ("Penjelasan Umum" if is_penjelasan else "Mukadimah")
                )
                last_pasal_num = 0

                for page_num in range(start_page, min(end_page, len(pdf_doc)) + 1):
                    raw_text = pdf_doc[page_num - 1].get_text()
                    text = normalize_page_text(raw_text, apply_ocr_cleanup=spec.apply_ocr_cleanup)
                    if not text:
                        continue

                    if is_lampiran:
                        page_pasal = section
                        found_nums: list[int] = []
                    else:
                        found_nums, last_pasal_num = extract_monotonic_pasal_headings(
                            text,
                            max_pasal=spec.max_pasal,
                            last_pasal_num=last_pasal_num,
                            strict_sequential=not is_penjelasan,
                        )
                        if found_nums:
                            if len(found_nums) == 1:
                                page_pasal = f"{prefix}Pasal {found_nums[0]}"
                            else:
                                page_pasal = (
                                    f"{prefix}Pasal {found_nums[0]} - Pasal {found_nums[-1]}"
                                )
                            current_pasal = f"{prefix}Pasal {found_nums[-1]}"
                        else:
                            page_pasal = current_pasal

                    docs.append(
                        Document(
                            page_content=text,
                            metadata={
                                "source": spec.filename,
                                "regulasi": spec.regulasi,
                                "valid_page_pasals": found_nums,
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
    """Pecah halaman menjadi chunk 1000/200, buang fragmen <80 char, sisipkan contextual header."""
    splitter = RecursiveCharacterTextSplitter(
        chunk_size=1000,
        chunk_overlap=200,
        separators=["\nPasal ", "\nBAB ", "\n\n", "\n", " "],
    )
    raw_chunks = splitter.split_documents(page_docs)

    curated_chunks: list[Document] = []
    for chunk in raw_chunks:
        body = chunk.page_content.strip()
        valid_page_pasals: list[int] = chunk.metadata.pop("valid_page_pasals", [])
        if len(body) < MIN_CHUNK_CHARS:
            continue

        section = chunk.metadata.get("section", "")
        prefix = "Penjelasan " if section == "Penjelasan" else ""
        if valid_page_pasals:
            for raw_line in body.splitlines():
                m = PASAL_LINE_RE.match(raw_line.strip())
                if m and int(m.group(1)) in valid_page_pasals:
                    chunk.metadata["pasal_terdeteksi"] = f"{prefix}Pasal {int(m.group(1))}"
                    break

        reg = chunk.metadata["regulasi"]
        pasal = chunk.metadata["pasal_terdeteksi"]
        page = chunk.metadata["page"]
        header = f"[Regulasi: {reg} | Bagian: {section} | {pasal} | hlm. {page}]\n"
        chunk.page_content = header + body
        chunk.metadata["chunk_id"] = len(curated_chunks)
        curated_chunks.append(chunk)

    return curated_chunks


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
    manifest["sha256"] = {
        fname: hashlib.sha256((index_dir / fname).read_bytes()).hexdigest()
        for fname in ("index.faiss", "index.pkl")
        if (index_dir / fname).is_file()
    }
    (index_dir / "manifest.json").write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False),
        encoding="utf-8",
    )
    return manifest


def main() -> None:
    """Entrypoint CLI untuk menjalankan pipeline Semantic RAG (PDF -> FAISS)."""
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
