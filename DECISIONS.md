# Architecture Decision Records (DECISIONS.md)

Dokumen ini mencatat keputusan arsitektur utama (*trade-off*, konteks, dan konsekuensi) sepanjang pembangunan **PajakAI Copilot**.

---

## ADR-001: Manajemen Lingkungan dengan `uv` + Python 3.12 Terisolasi & Security Gate SQLite Checkpointer

- **Status:** Diterima (Fase 0)
- **Konteks:** Mesin pengembangan lokal menggunakan Python 3.14, sementara paket C-extension AI (`faiss-cpu`, `pymupdf`) serta ekosistem LangChain/Gradio membutuhkan Python 3.11/3.12 yang stabil dan konsisten dengan *container* produksi. Selain itu, paket `langgraph-checkpoint-sqlite < 3.0.1` memiliki kerentanan keamanan *CVE-2025-67644*.
- **Keputusan:**
  1. Menggunakan `uv` dengan `.python-version = 3.12` dan `requires-python = ">=3.12,<3.13"` di `pyproject.toml` sehingga lingkungan `.venv` terisolasi sepenuhnya dari Python global dan konsisten dengan *base image* `python:3.12-slim` di Fase 5.
  2. Mengunci batas bawah `langgraph-checkpoint-sqlite>=3.0.1` dan `gradio[mcp]>=5.32.0` serta memverifikasinya secara otomatis melalui `scripts/verify_fase0.py`.
- **Konsekuensi:** *Lockfile* (`uv.lock`) menjamin reproduksibilitas lintas mesin dan Docker *build* yang jauh lebih cepat.

---

## ADR-002: Hybrid Model Routing (Google Gemini + Groq) & API Embedding `gemini-embedding-001`

- **Status:** Diterima (Fase 0)
- **Konteks:** Proyek menargetkan biaya bootstrap \$0/bulan dengan ketahanan lintas penyedia (*cross-provider fallback*) via `.with_fallbacks()` dan *image* Docker yang ringan untuk kontainer *cloud* ber-RAM 512 MB–1 GB.
- **Keputusan:**
  1. **Hybrid Model Routing:**
     - **Tier Cepat/Hemat** (Router, Text-to-SQL, Ekstraksi): Primary `google_genai:models/gemini-4-hydrogen` $\to$ Fallback `groq:openai/gpt-oss-120b`.
     - **Tier Penalaran Kuat** (Synthesizer, Reflector, LLM-as-a-Judge): Primary `groq:openai/gpt-oss-120b` $\to$ Fallback `google_genai:models/gemini-4-hydrogen`.
     - Seluruh model diinisialisasi dengan `max_retries=0` dan `timeout` eksplisit (`LLM_TIMEOUT_SECONDS=20`) agar kegagalan 429/5xx segera dialihkan ke penyedia cadangan tanpa *cascading timeout*.
     - Parsing spec menggunakan `split(":", 1)` ke `init_chat_model(model=model_id, model_provider=provider)` sehingga model ID bergaris miring (`/`) diteruskan tanpa konflik.
  2. **Embedding:** Menggunakan `gemini-embedding-001` (dimensi MRL `768`) melalui Google GenAI API ketimbang model lokal berbasis PyTorch agar ukuran *image* Docker tetap ringkas dan *cold start* cepat.
  3. **Redaksi Rahasia:** Prefix API key Groq (`gsk_`) akan dimasukkan dalam daftar pola redaksi LangSmith pada Fase 4 bersama `AIza`, `sk-`, dan `lsv2_`.
- **Konsekuensi:** Beban *rate limit* terbagi rata antar dua penyedia gratis, latensi rendah, dan semua model tetap dapat diganti melalui `.env` tanpa mengubah kode.

---

## ADR-003: Hybrid RAG (FAISS + SQLite Read-Only `sqlglot`) & Kurasi Pemisahan Halaman Tabular

- **Status:** Diterima (Fase 1)
- **Konteks:** Korpus regulasi PPh 21 terdiri dari dua jenis data yang sangat berbeda: (1) teks normatif pasal, penjelasan, dan contoh kasus (PP 58/2023, PMK 168/2023, PMK 105/2025), serta (2) tabel angka presisi (125 lapisan TER A/B/C pada hlm 11–24 PP 58/2023 yang teks PDF-nya berasal dari OCR, serta 133 kode KLU pada 29 halaman Lampiran A PMK 105/2025). Memecah tabel angka ke dalam *chunk* vektor menyebabkan terpotongnya batas lapisan dan halusinasi angka.
- **Keputusan:**
  1. **Structured RAG (`data/pajak.db` + `src/rag/sql_engine.py`):** Seluruh data tabular resmi (8 PTKP, 125 lapisan TER A/B/C tervalidasi terhadap teks terbilang & kontinuitas batas, 5 lapisan Pasal 17 UU HPP, dan 133 kode KLU PMK 105/2025) disimpan dalam SQLite dengan pertahanan 3 lapis: validasi AST `sqlglot` (hanya 1 `SELECT`, *allowlist* tabel/kolom/fungsi SQL, blokir `sqlite_master`/`PRAGMA`/`UNION`/`CROSS JOIN`/maks 2 tabel), koneksi URI `mode=ro` + `PRAGMA query_only = ON`, serta injeksi/pembatasan `LIMIT 50` + *progress handler timeout* 2 detik.
  2. **Semantic RAG (`data/faiss_index/` + `src/rag/ingest_pdfs.py`):** Indeks FAISS hanya mengindeks teks hukum yang relevan (PP 58/2023 hlm 1–10 dengan pembersihan artefak OCR, PMK 168/2023 penuh hlm 1–69, PMK 105/2025 hlm 1–8 & 38–43) menggunakan `gemini-embedding-001` (768-dim) dengan *monotonic Pasal tracking*, *contextual header* per chunk, pembuangan fragmen `< 80` char, dan penalti ringan `Mukadimah`, sementara lampiran tabel TER & 29 halaman daftar KLU dikecualikan agar tidak mempolusi hasil retrieval.
- **Konsekuensi:** Pencarian tarif dan kelayakan KLU mencapai akurasi 100% deterministik dengan latensi sub-milidetik, sedangkan retrieval pasal hukum lebih bersih dan akurat tanpa artefak OCR tabel.

---

## ADR-004 s.d. ADR-006 (Direncanakan untuk Fase 2–5)

- **ADR-004 (Fase 2):** *Code Delegation* (kalkulator Python murni) vs perhitungan oleh LLM & Frankfurter FX API vs kurs KMK Kemenkeu.
- **ADR-005 (Fase 3):** *Agentic Workflow* terdekomposisi (Router + Parallel + Reflection) vs ReAct otonom murni (*Agency-Reliability Tradeoff*).
- **ADR-006 (Fase 5):** Neon Free Postgres vs Supabase Free / SQLite lokal untuk *checkpointer* produksi.
