# PajakAI Copilot

Asisten AI *agentic* untuk simulasi dan verifikasi **PPh 21 Pegawai Tetap Indonesia** (**PP 58/2023**, **PMK 168/2023**, & **Insentif PPh 21 DTP 2026 PMK 105/2025**) dengan kalkulasi Python deterministik (0% kesalahan aritmetika), *Hybrid RAG* (FAISS + SQLite *read-only* `sqlglot`), konversi kurs otomatis (Frankfurter API), dan audit sitasi pasal (*Reflection*).

> **Disclaimer:** PajakAI Copilot bersifat edukatif untuk simulasi dan verifikasi referensi regulasi publik, bukan nasihat hukum atau pajak resmi yang mengikat. Jangan memasukkan NIK, NPWP, atau data pribadi asli.

---

## Status Pengembangan

- [x] **Fase 0:** Persiapan Lingkungan (`uv` + Python 3.12), Tech Stack (Gemini + Groq), & Struktur Repositori Modular
- [x] **Fase 1:** Kurasi Data Regulasi (PP 58/2023, PMK 168/2023, PMK 105/2025), *Hybrid RAG* (SQLite `sqlglot` + FAISS 305 chunk), & *Golden Dataset* LangSmith (`pajakai-golden-v1`, 45 kasus)
- [x] **Fase 2:** Prompt Modular 7 Bagian (`prompts/*.md`), Skema Pydantic (`src/schemas.py`), Kalkulator Deterministik (`src/tools/calculators.py`), & Frankfurter FX Wrapper (`src/tools/fx_api.py`)
- [ ] **Fase 3:** Orkestrasi LangGraph (`StateGraph` + *Reflection*) & Evaluasi 3 Lapis
- [ ] **Fase 4:** Antarmuka Hybrid (FastAPI + Gradio MCP Server), Hardening Keamanan, & CI/CD
- [ ] **Fase 5:** Containerization, Neon Postgres Checkpointer, & Cloud Deployment
- [ ] **Fase 6:** Packaging Portofolio & Peluncuran

---

## Quickstart Lokal (Fase 0)

### 1. Prasyarat
- [`uv`](https://docs.astral.sh/uv/) (otomatis mengelola Python `3.12` terisolasi sesuai `.python-version`).

### 2. Instalasi Dependensi
```powershell
uv sync
```

### 3. Konfigurasi Kredensial
Salin `.env.example` menjadi `.env` lalu isi API key Anda (Google AI Studio, Groq, LangSmith, dan opsional Neon Postgres):
```powershell
Copy-Item .env.example .env
```

### 4. Verifikasi Lingkungan & Bangun Data Hybrid RAG (Fase 0 & Fase 1)
```powershell
# Audit lokal & live Fase 0
uv run python scripts/verify_fase0.py --check-live

# Bangun ulang CSV resmi, SQLite pajak.db, indeks FAISS, & sinkron LangSmith (opsional jika belum ada)
uv run python scripts/extract_seed_csvs.py
uv run python -m src.rag.build_sqlite
uv run python -m src.rag.ingest_pdfs
uv run python evals/seed_langsmith.py

# Jalankan seluruh unit test (Fase 1 & Fase 2 — biaya LLM $0) & audit Exit Gate
uv run pytest tests/test_calculators.py tests/test_sql_security.py tests/test_fx_api.py -v
uv run python scripts/verify_fase1.py --check-live
uv run python scripts/verify_fase2.py --check-live
```

---

## Struktur Repositori

Lihat [DECISIONS.md](DECISIONS.md) untuk catatan keputusan arsitektur (*Architecture Decision Records*).
