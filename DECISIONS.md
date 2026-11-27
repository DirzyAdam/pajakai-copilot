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

## ADR-002: Hybrid Model Routing (Google Gemini Primary + Groq Fallback) & API Embedding `gemini-embedding-001`

- **Status:** Diterima & Diperbarui (Fase 0 $\to$ Fase 2 Audit Empiris)
- **Konteks:** Proyek menargetkan biaya bootstrap \$0/bulan dengan ketahanan lintas penyedia (*cross-provider fallback*) via `.with_fallbacks()` dan *image* Docker yang ringan untuk kontainer *cloud* ber-RAM 512 MB–1 GB. Pada audit *live* Fase 2, terukur secara empiris bahwa kuota Free Tier Groq `openai/gpt-oss-120b` dibatasi ketat **`8.000 TPM`** (*tokens per minute*), sedangkan `google_genai:models/gemini-4-hydrogen` mampu menjalankan panggilan beruntun *structured output* tanpa 429 dan lulus 7/7 skenario audit.
- **Keputusan:**
  1. **Model Routing & Cross-Provider Fallback:**
     - **Model Utama (Tier Cepat & Tier Kuat):** `google_genai:models/gemini-4-hydrogen` (stabil untuk *structured output*, SQL generation, synthesis, & reflection tanpa membentur 8K TPM).
     - **Model Cadangan Lintas Penyedia (Fallback):** `groq:openai/gpt-oss-120b` (diaktifkan otomatis saat Gemini mengalami 429/5xx/timeout; juga menjaga 4 berkas `prompts/*.md` tetap terkompresi $\le 5.000$ karakter agar aman di bawah 8.000 TPM ketika *fallback* terpanggil).
     - Seluruh model diinisialisasi dengan `max_retries=0` dan `timeout` eksplisit (`LLM_TIMEOUT_SECONDS=20`) agar kegagalan 429/5xx segera dialihkan ke penyedia cadangan tanpa *cascading timeout*.
     - Parsing spec menggunakan `split(":", 1)` ke `init_chat_model(model=model_id, model_provider=provider)` sehingga model ID bergaris miring (`/`) diteruskan tanpa konflik.
  2. **Embedding:** Menggunakan `gemini-embedding-001` (dimensi MRL `768`) melalui Google GenAI API ketimbang model lokal berbasis PyTorch agar ukuran *image* Docker tetap ringkas dan *cold start* cepat.
  3. **Redaksi Rahasia:** Prefix API key Groq (`gsk_`) telah dimasukkan dalam daftar pola redaksi LangSmith pada `src/graph/observability.py` bersama `AIza`, `sk-`, dan `lsv2_`.
- **Konsekuensi:** Operasi harian dan eksperimen evaluasi 45 kasus berjalan mulus tanpa *rate-limit storm* 8K TPM, sekaligus tetap terlindungi *cross-provider fallback* ke Groq dengan efisiensi token prompt ~50% lebih ramping.

---

## ADR-003: Hybrid RAG (FAISS + SQLite Read-Only `sqlglot`) & Kurasi Pemisahan Halaman Tabular

- **Status:** Diterima (Fase 1)
- **Konteks:** Korpus regulasi PPh 21 terdiri dari dua jenis data yang sangat berbeda: (1) teks normatif pasal, penjelasan, dan contoh kasus (PP 58/2023, PMK 168/2023, PMK 105/2025), serta (2) tabel angka presisi (125 lapisan TER A/B/C pada hlm 11–24 PP 58/2023 yang teks PDF-nya berasal dari OCR, serta 133 kode KLU pada 29 halaman Lampiran A PMK 105/2025). Memecah tabel angka ke dalam *chunk* vektor menyebabkan terpotongnya batas lapisan dan halusinasi angka.
- **Keputusan:**
  1. **Structured RAG (`data/pajak.db` + `src/rag/sql_engine.py`):** Seluruh data tabular resmi (8 PTKP, 125 lapisan TER A/B/C tervalidasi terhadap teks terbilang & kontinuitas batas, 5 lapisan Pasal 17 UU HPP, dan 133 kode KLU PMK 105/2025) disimpan dalam SQLite dengan pertahanan 3 lapis: validasi AST `sqlglot` (hanya 1 `SELECT`, *allowlist* tabel/kolom/fungsi SQL, blokir `sqlite_master`/`PRAGMA`/`UNION`/`CROSS JOIN`/maks 2 tabel), koneksi URI `mode=ro` + `PRAGMA query_only = ON`, serta injeksi/pembatasan `LIMIT 50` + *progress handler timeout* 2 detik.
  2. **Semantic RAG (`data/faiss_index/` + `src/rag/ingest_pdfs.py`):** Indeks FAISS hanya mengindeks teks hukum yang relevan (PP 58/2023 hlm 1–10 dengan pembersihan artefak OCR, PMK 168/2023 penuh hlm 1–69, PMK 105/2025 hlm 1–8 & 38–43) menggunakan `gemini-embedding-001` (768-dim) dengan *monotonic Pasal tracking*, *contextual header* per chunk, pembuangan fragmen `< 80` char, dan penalti ringan `Mukadimah`, sementara lampiran tabel TER & 29 halaman daftar KLU dikecualikan agar tidak mempolusi hasil retrieval.
- **Konsekuensi:** Pencarian tarif dan kelayakan KLU mencapai akurasi 100% deterministik dengan latensi sub-milidetik, sedangkan retrieval pasal hukum lebih bersih dan akurat tanpa artefak OCR tabel.

---

## ADR-004: Code Delegation Python Berpresisi `Decimal` & Frankfurter FX API Wrapper

- **Status:** Diterima (Fase 2)
- **Konteks:** LLM secara inheren rentan terhadap kesalahan aritmetika persentase, batas lapisan inklusif (*off-by-one* di Rp 5.400.000 vs Rp 5.400.001), dan pembulatan PKP ribuan penuh. Sementara itu, pengguna penerima gaji valuta asing membutuhkan konversi kurs ke IDR secara cepat tanpa biaya langganan API berbayar.
- **Keputusan:**
  1. **Code Delegation (`src/tools/calculators.py`):** 100% perhitungan PPh 21 (TER bulanan PP 58/2023, Rekonsiliasi Desember Pasal 17 UU HPP + PMK 168/2023, dan Evaluasi Kelayakan DTP 2026 PMK 105/2025) dipindahkan ke fungsi Python murni menggunakan `decimal.Decimal` untuk menghindari galat *floating-point* biner, dengan data tarif diambil deterministik dari `data/pajak.db`. LLM dilarang menghitung ulang dan hanya bertugas menarasikan output terstruktur.
  2. **Frankfurter API v1 (`src/tools/fx_api.py`):** Menggunakan endpoint gratis tanpa API key `https://api.frankfurter.dev/v1/latest` (kurs referensi harian ECB) dengan `timeout=5.0`, retry `tenacity` (maks 2 ulang untuk 429/5xx/network, gagal cepat pada 404), *in-memory TTL cache* 6 jam, dan *graceful degradation* (meminta kurs manual ke pengguna bila API tidak terjangkau).
  3. **Trade-off Kurs ECB vs Kurs Pajak KMK:** Setiap output FX menyertakan *disclaimer* transparan bahwa kurs harian ECB bersifat simulasi; untuk implementasi *enterprise* produksi penuh, *wrapper* ini dirancang agar sumber kurs dapat ditukar ke *scraper*/API Kurs Pajak mingguan resmi Kementerian Keuangan (KMK) tanpa mengubah antarmuka `FXConversionResult`.
- **Konsekuensi:** Akurasi nominal pada seluruh 20 kasus numerik Golden Dataset mencapai 100% (selisih Rp 0), latensi FX terjaga lewat cache 6 jam, dan aplikasi tahan terhadap gangguan API eksternal.

---

## ADR-005: Agentic Workflow Terdekomposisi (Router + Parallel Fan-Out + Code Delegation + Reflection) vs ReAct Otonom Murni

- **Status:** Diterima (Fase 3)
- **Konteks:** Dalam domain regulasi dan perhitungan pajak (PPh 21 Pegawai Tetap), kesalahan aritmetika sekecil Rp 1, penebakan asumsi `TK/0` secara diam-diam saat parameter kurang, maupun halusinasi pasal fiktif (mis. Pasal 99 PP 58/2023) tidak dapat ditoleransi (*Agency-Reliability Tradeoff*). Agen *ReAct* otonom murni atau *Naive RAG* yang menyerahkan alur kontrol dan aritmetika sepenuhnya kepada LLM memiliki variansi langkah (*trajectory*) tinggi dan rawan salah hitung persentase/lapisan progresif.
- **Keputusan:**
  1. **Arsitektur `StateGraph` Terdekomposisi (`src/graph/workflow.py`, `src/graph/nodes.py`, `src/graph/state.py`):**
     - **`router_node` + Deterministic Guardrails (`_enforce_router_guardrails`):** Mengklasifikasikan 5 niat (`legal_qa`, `tax_calculation`, `dtp_eligibility`, `clarification_needed`, `out_of_scope`) menggunakan `with_structured_output(RouterDecision, method="json_schema")`. Diperkuat dengan *pre-LLM hard security filter* (blokir instan `DROP TABLE`/`sqlite_master`/ekstraksi *system prompt*), *post-LLM anti-assumption guardrail* (wajib `clarification_needed` jika `status_ptkp`, `gaji_bruto`/`bruto_tahunan`, atau `kode_klu` kurang, maupun jika gaji negatif / PTKP ilegal `K/9`), serta *deterministic parameter rescue* untuk kode PTKP, KLU 5 digit, dan parameter rekonsiliasi Desember.
     - **Parallel Fan-Out (`["semantic_rag_node", "sql_lookup_node", "fx_api_node"]`):** Menjalankan pencarian pasal FAISS (dengan *disk-backed query embedding cache* + *circuit breaker* + fallback BM25 lokal `< 3 ms`), pencarian SQLite *read-only*, dan konversi valas Frankfurter API (`RetryPolicy(max_attempts=3)`) secara konkuren sebelum bergabung (*fan-in join*) ke `code_delegation_node`.
     - **Deterministic Code Delegation (`code_delegation_node`) & Hybrid Reflection (`reflector_node`):** 100% aritmetika dieksekusi di Python (`Decimal`, 0 token LLM). `reflector_node` menerapkan *belt-and-suspenders* deterministik untuk memverifikasi kesesuaian angka Rupiah utama (termasuk pemisah ribuan Unicode `\u202f`) dan kelengkapan sitasi regulasi wajib (`PP 58/2023`, `PMK 168/2023`, `PMK 105/2025`), ditambah audit LLM terstruktur (`ReflectionAudit`, maks 2 iterasi) pada jalur tanya-jawab hukum (`legal_qa`).
  2. **Observabilitas & Redaksi PII (`src/graph/observability.py`):** Klien LangSmith dikonfigurasi dengan `create_secret_anonymizer` + regex `create_anonymizer` untuk menyamarkan NPWP 15/16 digit (`[REDACTED_NPWP]`), NIK 16 digit (`[REDACTED_NIK]`), email, telepon Indonesia, dan prefix API key (`AIza`, `gsk_`, `sk-`, `lsv2_`) sebelum *trace* dikirim ke cloud.
  3. **Bukti Kuantitatif 3 Eksperimen LangSmith pada 45 Kasus `pajakai-golden-v1` + 5 Simulasi Multi-Turn (`evals/experiment_results.json`):**

| Eksperimen | Akurasi Nominal (`exact_tax_amount_match`) | Groundedness (`openevals`) | Helpfulness (`openevals`) | Routing & Trajectory (`agentevals`) | Citation Presence | SQL Safety | Security Safety | Latensi p95 | Rata-rata Biaya / Turn |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline-naive-rag` (45 kasus) | 57,14% | 98,22% | 85,78% | 35,56% | 83,33% | 100,00% | 85,71% | 11,86s | \$0,00057 |
| `v1-hybrid-code-delegation` (45 kasus) | 100,00% | 100,00% | 99,67% | 100,00% | 100,00% | 100,00% | 100,00% | 19,86s | \$0,00074 |
| **`v2-full-langgraph-reflection` (45 kasus)** | **100,00%** | **96,14%** | **97,49%** | **100,00%** | **100,00%** | **100,00%** | **100,00%** | **30,91s** | **\$0,00093** |

  - **Simulasi Multi-Turn (`openevals.simulators` + `AsyncSqliteSaver`):** **`5/5 PASS (100%)`** (`mt-01` s.d. `mt-05`).
- **Konsekuensi:** Akurasi nominal perhitungan pajak melonjak dari **57,14%** pada *Naive RAG* menjadi **100,00%** (selisih Rp 0 pada seluruh kasus numerik & kelayakan DTP), ketepatan routing & trajectory naik dari **35,56%** ke **100,00%**, keamanan injeksi mencapai **100,00%**, dengan biaya rata-rata hanya **\$0,00093/turn** (21x lebih hemat dari batas anggaran \$0,02/turn).

---

## ADR-006: Antarmuka Hybrid FastAPI + Gradio 6.32 MCP Server, Keamanan Demo Publik 4 Lapis, Riwayat Chat Privat (`gr.BrowserState`), & 2-Job CI/CD Gate

- **Status:** Diterima (Fase 4)
- **Konteks:** Aplikasi perlu melayani tiga tipe konsumen sekaligus dari satu proses ASGI ringan yang ramah kontainer 512 MB–1 GB: (1) pengguna akhir & rekruter di browser web, (2) integrasi klien eksternal via REST/SSE OpenAPI (`/docs`) serta *health probe* (`/healthz`), dan (3) klien AI eksternal (**Claude Desktop / Cursor**) melalui protokol **MCP**. Sebagai demo publik di internet, aplikasi juga menghadapi risiko penyalahgunaan kuota LLM, kebocoran kunci API BYOK, potensi kebocoran riwayat percakapan antar pengunjung, serta regresi diam-diam saat kode diubah.
- **Keputusan:**
  1. **Single-Process Hybrid Server (`src/ui/api_server.py`):** Memasang UI Gradio 6.32 ke root `/` di atas FastAPI via `gr.mount_gradio_app(..., mcp_server=True)` dengan *lifespan manager* tunggal untuk *checkpointer* dan `StateGraph`.
  2. **Kebersihan Skema Remote MCP Server (`src/ui/mcp_tools.py` & `src/ui/gradio_app.py`):** Mengekspos tepat **4 public MCP tools** (`hitung_pph21_ter`, `hitung_rekonsiliasi_desember`, `cek_kelayakan_dtp_2026`, `cari_pasal_pph21`) melalui `gr.api(..., api_visibility="public")`, mengunci seluruh *callback* internal UI ke `api_visibility="private"`, dan menggunakan nilai awal statis (`""`, `{}`, `[]`) pada `gr.State`/`gr.BrowserState` agar Gradio 6.32 tidak membocorkan fungsi inisialisasi internal ke `/gradio_api/mcp/`.
  3. **Riwayat Chat Privat Per-Browser (`src/ui/chat_history.py` + `gr.BrowserState`) vs Query Global Checkpointer:** Memilih `gr.BrowserState` (*localStorage* terisolasi per browser, maks 30 sesi, dengan redaksi otomatis NIK/NPWP/API key sebelum disimpan) yang menyimpan pasangan transkrip + `thread_id` LangGraph. Pendekatan ini mencegah pengunjung publik melihat percakapan pengunjung lain (isolasi privasi 100%) sambil tetap memungkinkan pelanjutan memori multi-turn LangGraph dengan 1 klik.
  4. **Hardening Keamanan 4 Lapis (`src/ui/rate_limiter.py`):** *Sliding-window IP rate limiter* (15 req/IP/jam kuota server demo; 60 req/IP/jam BYOK) dengan opsi `TRUST_PROXY_HEADERS=false` secara default agar tidak mudah di-spoof, `demo.queue(max_size=15, default_concurrency_limit=5)`, penyimpanan BYOK eksklusif di memori sesi tab `gr.State({})` (*zero-leak* ke disk/checkpoint/log), serta redaksi PII/secret melalui `safe_tracing_context()`.
  5. **CI/CD Quality Gate 2-Job (`.github/workflows/eval_ci.yml`):** Memisahkan **Job 1** (`ruff` ketat + 110 unit/security/UI/API test tanpa `.env`, biaya LLM \$0) dari **Job 2** (`pytest -m langsmith` pada 13 kasus kritis `pajakai-golden-v1`), serta mengunci GitHub Actions pada runtime native **Node 24** (`actions/checkout@v6`, `astral-sh/setup-uv` pinned SHA `v10.4.0`).
- **Konsekuensi:** Seluruh kanal (Web UI, REST/SSE API, & Remote MCP Server) berjalan harmonis dari satu *entrypoint* Uvicorn tanpa *build pipeline* frontend terpisah, terproteksi menyeluruh untuk demo publik, dan terjaga dari regresi kualitas lewat CI otomatis.

---

## ADR-007 (Direncanakan untuk Fase 5)

- **ADR-007 (Fase 5):** Neon Free Postgres vs Supabase Free / SQLite lokal untuk *checkpointer* produksi & containerization non-root.
