# Architecture Decision Records (DECISIONS.md)

Dokumen ini mencatat keputusan arsitektur utama (*trade-off*, konteks, dan konsekuensi) sepanjang pembangunan **PajakAI Copilot**.

## Ringkasan Indeks Keputusan

| ADR | Keputusan Arsitektur | Trade-Off Utama yang Diselesaikan |
| :--- | :--- | :--- |
| **[ADR-001](#adr-001-manajemen-lingkungan-dengan-uv--python-312-terisolasi--security-gate-sqlite-checkpointer)** | `uv` + Python 3.12 Terisolasi & Security Floor | Reproduksibilitas *lockfile*, stabilitas C-extension `faiss-cpu`, & mitigasi CVE-2025-67644 |
| **[ADR-002](#adr-002-hybrid-model-routing-google-gemini-primary--groq-fallback--api-embedding-gemini-embedding-001)** | Hybrid Model Routing + `max_retries=0` + Embedding API | Penghematan biaya ~15x–25x (`$0,00100/turn`) & *failover* cepat lintas penyedia tanpa *cascading timeout* |
| **[ADR-003](#adr-003-hybrid-rag-faiss--sqlite-read-only-sqlglot--kurasi-pemisahan-halaman-tabular)** | Hybrid RAG (FAISS + SQLite Read-Only `sqlglot`) | Akurasi lookup 125 TER & 133 KLU 100% deterministik tanpa mempolusi *vector store* |
| **[ADR-004](#adr-004-code-delegation-python-berpresisi-decimal--frankfurter-fx-api-wrapper)** | Code Delegation Python `Decimal` + Frankfurter FX API | 0% kesalahan aritmetika pajak & simulasi valas gratis (modular untuk *upgrade* kurs KMK *enterprise*) |
| **[ADR-005](#adr-005-agentic-workflow-terdekomposisi-router--parallel-fan-out--code-delegation--reflection-vs-react-otonom-murni)** | Agentic Workflow Terdekomposisi vs ReAct Otonom Murni | *Agency-Reliability Tradeoff*: lonjakan akurasi nominal `57,14% -> 100%` & routing `35,56% -> 100%` |
| **[ADR-006](#adr-006-antarmuka-hybrid-fastapi--gradio-632-mcp-server-keamanan-demo-publik-4-lapis-riwayat-chat-privat-grbrowserstate--2-job-cicd-gate)** | Hybrid FastAPI + Gradio 6.32 MCP Server & 2-Job CI/CD | Satu proses ASGI melayani Web UI, REST/SSE, & Remote MCP (*in-process fast path*) + gerbang eval CI |
| **[ADR-007](#adr-007-neon-free-postgres-asyncpostgressaver-vs-supabase-free--sqlite-lokal--multi-stage-non-root-container-di-google-cloud-run)** | Neon Free Postgres (`AsyncPostgresSaver`) & Cloud Run `asia-east1` | Persistensi *multi-turn* tahan *restart* & *auto-suspend* pada infrastruktur Tier 1 Always-Free `$0/bulan` |
| **[ADR-008](#adr-008-hardening-cybersecurity-anti-denial-of-wallet--right-to-erasure-sebelum-rilis-publik)** | Hardening Cybersecurity, Anti-Denial-of-Wallet, & Right-to-Erasure | Penutupan *XFF spoofing*, isolasi BYOK, kuota global, XSS, & GFE `/health` |
| **[ADR-009](#adr-009-migrasi-semantic-rag-ke-unified-neon-postgresql-pgvector-hnsw--stemmer-indonesia-tsvector-hybrid-rrf--strict-zero-faiss-docker)** | Unified Neon Postgres (`pgvector` HNSW + Stemmer ID `tsvector` RRF) | Menghapus `pickle`/FAISS di produksi (0% CWE-502), *always-on* Hybrid RRF, & image Docker lebih ramping |
| **[ADR-010](#adr-010-perluasan-cakupan-pph-21-pegawai-tidak-tetap-pekerja-lepas--bukan-pegawai-freelancer-serta-klarifikasi-subjek-edukatif)** | Pegawai Tidak Tetap (TER Harian & DTP 2026) & Bukan Pegawai (Freelancer) | Memisahkan rumus TER Harian vs 50% × Pasal 17 tanpa PTKP & mencegah salah klasifikasi istilah campuran (*pegawai lepas/freelancer*) |
| **[ADR-011](#adr-011-tool-kalender-hari-kerja-deterministik-stdlib-calendar--katalog-skb-3-menteri--guardrail-anti-perkalian-llm)** | Kalender Hari Kerja Deterministik (`calendar_utils.py`) & Katalog SKB 3 Menteri | Menghapus 100% tebakan kalender/perkalian harian di router LLM, melampaui keterbatasan API pihak ketiga, & menyertakan pembanding subjek gamblang |

---

## ADR-001: Manajemen Lingkungan dengan `uv` + Python 3.12 Terisolasi & Security Gate SQLite Checkpointer

- **Status:** Diterima
- **Konteks:** Mesin pengembangan lokal menggunakan Python 3.14, sementara paket C-extension AI (`faiss-cpu`, `pymupdf`) serta ekosistem LangChain/Gradio membutuhkan Python 3.11/3.12 yang stabil dan konsisten dengan *container* produksi. Selain itu, paket `langgraph-checkpoint-sqlite < 3.0.1` memiliki kerentanan keamanan *CVE-2025-67644*.
- **Keputusan:**
  1. Menggunakan `uv` dengan `.python-version = 3.12` dan `requires-python = ">=3.12,<3.13"` di `pyproject.toml` sehingga lingkungan `.venv` terisolasi sepenuhnya dari Python global dan konsisten dengan *base image* produksi `python:3.12-slim`.
  2. Mengunci batas bawah `langgraph-checkpoint-sqlite>=3.0.1` dan `gradio[mcp]>=5.32.0` serta memverifikasinya secara otomatis melalui `tests/test_system_integrity.py` dan `scripts/verify_system.py`.
- **Konsekuensi:** *Lockfile* (`uv.lock`) menjamin reproduksibilitas lintas mesin dan Docker *build* yang jauh lebih cepat.

---

## ADR-002: Hybrid Model Routing (Google Gemini Primary + Groq Fallback) & API Embedding `gemini-embedding-001`

- **Status:** Diterima (Diperbarui berdasarkan hasil benchmark empiris)
- **Konteks:** Proyek menargetkan biaya bootstrap \$0/bulan dengan ketahanan lintas penyedia (*cross-provider fallback*) via `.with_fallbacks()` dan *image* Docker yang ringan untuk kontainer *cloud* ber-RAM 512 MB–1 GB. Pada pengujian beban *live*, terukur secara empiris bahwa kuota Free Tier Groq `openai/gpt-oss-120b` dibatasi ketat **`8.000 TPM`** (*tokens per minute*), sedangkan `google_genai:models/gemini-4-hydrogen` mampu menjalankan panggilan beruntun *structured output* tanpa 429 dan lulus 7/7 skenario audit.
- **Keputusan:**
  1. **Model Routing & Cross-Provider Fallback:**
     - **Model Utama (Tier Cepat & Tier Kuat):** `google_genai:models/gemini-4-hydrogen` (stabil untuk *structured output*, ekstraksi parameter, synthesis, & reflection tanpa membentur 8K TPM).
     - **Model Cadangan Lintas Penyedia (Fallback):** `groq:openai/gpt-oss-120b` (diaktifkan otomatis saat Gemini mengalami 429/5xx/timeout; juga menjaga berkas `prompts/*.md` tetap terkompresi $\le 5.000$ karakter agar aman di bawah 8.000 TPM ketika *fallback* terpanggil).
     - Seluruh model diinisialisasi dengan `max_retries=0` dan `timeout` eksplisit (`LLM_TIMEOUT_SECONDS=30`) agar kegagalan 429/5xx segera dialihkan ke penyedia cadangan tanpa *cascading timeout*.
     - Parsing spec menggunakan `split(":", 1)` ke `init_chat_model(model=model_id, model_provider=provider)` sehingga model ID bergaris miring (`/`) diteruskan tanpa konflik.
  2. **Embedding:** Menggunakan `gemini-embedding-001` (dimensi MRL `768`) melalui Google GenAI API ketimbang model lokal berbasis PyTorch agar ukuran *image* Docker tetap ringkas dan *cold start* cepat.
  3. **Redaksi Rahasia:** Prefix API key Groq (`gsk_`) telah dimasukkan dalam daftar pola redaksi LangSmith pada `src/graph/observability.py` bersama `AIza`, `sk-`, dan `lsv2_`.
- **Konsekuensi:** Operasi harian dan eksperimen evaluasi 58 kasus berjalan mulus dengan perlindungan *cross-provider fallback* ke Groq (termasuk aktivasi otomatis *circuit breaker* saat kuota/spend cap Gemini tercapai) dan efisiensi token prompt ~50% lebih ramping. **Analisis Penghematan Biaya:** Berdasarkan pengukuran empiris di LangSmith (`evals/experiment_results.json`), biaya rata-rata terukur hanya **\$0,00100/turn** — sekitar **15x–25x lebih hemat** dibandingkan menjalankan seluruh node pada model *flagship* premium (`$0,015–$0,025/turn`) dan **20x di bawah** batas anggaran target `$0,02/turn`.

---

## ADR-003: Hybrid RAG (FAISS + SQLite Read-Only `sqlglot`) & Kurasi Pemisahan Halaman Tabular

- **Status:** Diterima *(Komponen Semantic RAG FAISS diperbarui ke Unified Neon `pgvector` + FTS RRF oleh [ADR-009](#adr-009-migrasi-semantic-rag-ke-unified-neon-postgresql-pgvector-hnsw--stemmer-indonesia-tsvector-hybrid-rrf--strict-zero-faiss-docker))*
- **Konteks:** Korpus regulasi PPh 21 terdiri dari dua jenis data yang sangat berbeda: (1) teks normatif pasal, penjelasan, dan contoh kasus (PP 58/2023, PMK 168/2023, PMK 105/2025), serta (2) tabel angka presisi (125 lapisan TER A/B/C pada hlm 11–24 PP 58/2023 yang teks PDF-nya berasal dari OCR, serta 133 kode KLU pada 29 halaman Lampiran A PMK 105/2025). Memecah tabel angka ke dalam *chunk* vektor menyebabkan terpotongnya batas lapisan dan halusinasi angka.
- **Keputusan:**
  1. **Structured RAG (`data/pajak.db` + `src/rag/sql_engine.py`):** Seluruh data tabular resmi (8 PTKP, 125 lapisan TER A/B/C tervalidasi terhadap teks terbilang & kontinuitas batas, 5 lapisan Pasal 17 UU HPP, dan 133 kode KLU PMK 105/2025) disimpan dalam SQLite dengan pertahanan 3 lapis: validasi AST `sqlglot` (hanya 1 `SELECT`, *allowlist* tabel/kolom/fungsi SQL, blokir `sqlite_master`/`PRAGMA`/`UNION`/`CROSS JOIN`/maks 2 tabel), koneksi URI `mode=ro` + `PRAGMA query_only = ON`, serta injeksi/pembatasan `LIMIT 50` + *progress handler timeout* 2 detik.
  2. **Semantic RAG (`data/faiss_index/` + `src/rag/ingest_pdfs.py`):** Indeks FAISS hanya mengindeks teks hukum yang relevan (PP 58/2023 hlm 1–10 dengan pembersihan artefak OCR, PMK 168/2023 penuh hlm 1–69, PMK 105/2025 hlm 1–8 & 38–43) menggunakan `gemini-embedding-001` (768-dim) dengan *monotonic Pasal tracking*, *contextual header* per chunk, pembuangan fragmen `< 80` char, dan penalti ringan `Mukadimah`, sementara lampiran tabel TER & 29 halaman daftar KLU dikecualikan agar tidak mempolusi hasil retrieval.
- **Konsekuensi:** Pencarian tarif dan kelayakan KLU mencapai akurasi 100% deterministik dengan latensi sub-milidetik, sedangkan retrieval pasal hukum lebih bersih dan akurat tanpa artefak OCR tabel.

---

## ADR-004: Code Delegation Python Berpresisi `Decimal` & Frankfurter FX API Wrapper

- **Status:** Diterima
- **Konteks:** LLM secara inheren rentan terhadap kesalahan aritmetika persentase, batas lapisan inklusif (*off-by-one* di Rp 5.400.000 vs Rp 5.400.001), dan pembulatan PKP ribuan penuh. Sementara itu, pengguna penerima gaji valuta asing membutuhkan konversi kurs ke IDR secara cepat tanpa biaya langganan API berbayar.
- **Keputusan:**
  1. **Code Delegation (`src/tools/calculators.py`):** 100% perhitungan PPh 21 (TER bulanan PP 58/2023, Rekonsiliasi Desember Pasal 17 UU HPP + PMK 168/2023, dan Evaluasi Kelayakan DTP 2026 PMK 105/2025) dipindahkan ke fungsi Python murni menggunakan `decimal.Decimal` untuk menghindari galat *floating-point* biner, dengan data tarif diambil deterministik dari `data/pajak.db`. LLM dilarang menghitung ulang dan hanya bertugas menarasikan output terstruktur.
  2. **Frankfurter API v1 (`src/tools/fx_api.py`):** Menggunakan endpoint gratis tanpa API key `https://api.frankfurter.dev/v1/latest` (kurs referensi harian ECB) dengan `timeout=5.0`, retry `tenacity` (maks 2 ulang untuk 429/5xx/network, gagal cepat pada 404), *in-memory TTL cache* 6 jam, dan *graceful degradation* (meminta kurs manual ke pengguna bila API tidak terjangkau).
  3. **Trade-off Kurs ECB vs Kurs Pajak KMK:** Setiap output FX menyertakan *disclaimer* transparan bahwa kurs harian ECB bersifat simulasi; untuk implementasi *enterprise* produksi penuh, *wrapper* ini dirancang agar sumber kurs dapat ditukar ke *scraper*/API Kurs Pajak mingguan resmi Kementerian Keuangan (KMK) tanpa mengubah antarmuka `FXConversionResult`.
- **Konsekuensi:** Akurasi nominal pada seluruh 32 kasus numerik Golden Dataset (diperluas ke Pegawai Tidak Tetap, Bukan Pegawai, & kalender hari kerja pada ADR-010/ADR-011) mencapai 100% (selisih Rp 0), latensi FX terjaga lewat cache 6 jam, dan aplikasi tahan terhadap gangguan API eksternal.

---

## ADR-005: Agentic Workflow Terdekomposisi (Router + Parallel Fan-Out + Code Delegation + Reflection) vs ReAct Otonom Murni

- **Status:** Diterima
- **Konteks:** Dalam domain regulasi dan perhitungan pajak (PPh 21 Pegawai Tetap), kesalahan aritmetika sekecil Rp 1, penebakan asumsi `TK/0` secara diam-diam saat parameter kurang, maupun halusinasi pasal fiktif (mis. Pasal 99 PP 58/2023) tidak dapat ditoleransi (*Agency-Reliability Tradeoff*). Agen *ReAct* otonom murni atau *Naive RAG* yang menyerahkan alur kontrol dan aritmetika sepenuhnya kepada LLM memiliki variansi langkah (*trajectory*) tinggi dan rawan salah hitung persentase/lapisan progresif.
- **Keputusan:**
  1. **Arsitektur `StateGraph` Terdekomposisi (`src/graph/workflow.py`, `src/graph/nodes.py`, `src/graph/state.py`):**
     - **`router_node` + Deterministic Guardrails (`_enforce_router_guardrails`):** Mengklasifikasikan 5 niat (`legal_qa`, `tax_calculation`, `dtp_eligibility`, `clarification_needed`, `out_of_scope`) menggunakan `with_structured_output(RouterDecision, method="json_schema")`. Diperkuat dengan *pre-LLM hard security filter* (blokir instan `DROP TABLE`/`sqlite_master`/ekstraksi *system prompt*), *post-LLM anti-assumption guardrail* (wajib `clarification_needed` jika `status_ptkp`, `gaji_bruto`/`bruto_tahunan`, atau `kode_klu` kurang, maupun jika gaji negatif / PTKP ilegal `K/9`), serta *deterministic parameter rescue* untuk kode PTKP, KLU 5 digit, dan parameter rekonsiliasi Desember.
     - **Parallel Fan-Out (`["semantic_rag_node", "sql_lookup_node", "fx_api_node"]`):** Menjalankan pencarian pasal *Semantic RAG* *(kini Unified Neon `pgvector` HNSW + Stemmed FTS RRF per ADR-009, dengan BM25 lokal offline untuk CI)*, pencarian SQLite *read-only*, dan konversi valas Frankfurter API (`RetryPolicy(max_attempts=3)`) secara konkuren sebelum bergabung (*fan-in join*) ke `code_delegation_node`.
     - **Deterministic Code Delegation (`code_delegation_node`) & Hybrid Reflection (`reflector_node`):** 100% aritmetika dieksekusi di Python (`Decimal`, 0 token LLM). `reflector_node` menerapkan *belt-and-suspenders* deterministik untuk memverifikasi kesesuaian angka Rupiah utama (termasuk pemisah ribuan Unicode `\u202f`) dan kelengkapan sitasi regulasi wajib (`PP 58/2023`, `PMK 168/2023`, `PMK 105/2025`), ditambah audit LLM terstruktur (`ReflectionAudit`, maks 2 iterasi) pada jalur tanya-jawab hukum (`legal_qa`).
  2. **Observabilitas & Redaksi PII (`src/graph/observability.py`):** Klien LangSmith dikonfigurasi dengan `create_secret_anonymizer` + regex `create_anonymizer` untuk menyamarkan NPWP 15/16 digit (`[REDACTED_NPWP]`), NIK 16 digit (`[REDACTED_NIK]`), email, telepon Indonesia, dan prefix API key (`AIza`, `gsk_`, `sk-`, `lsv2_`) sebelum *trace* dikirim ke cloud.
  3. **Bukti Kuantitatif 3 Eksperimen LangSmith pada dataset `pajakai-golden-v1` (45 kasus inti pada `baseline`/`v1`, diperluas menjadi 58 kasus penuh pada `v2` termasuk Pegawai Tidak Tetap, Bukan Pegawai, & Kalender Hari Kerja) + 5 Simulasi Multi-Turn (`evals/experiment_results.json`):**

| Eksperimen | Akurasi Nominal (`exact_tax_amount_match`) | Groundedness (`openevals`) | Helpfulness (`openevals`) | Routing & Trajectory (`agentevals`) | Citation Presence | SQL Safety | Security Safety | Latensi p95 | Rata-rata Biaya / Turn |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline-naive-rag` (45 kasus) | 57,14% | 98,22% | 85,78% | 35,56% | 83,33% | 100,00% | 85,71% | 11,86s | \$0,00057 |
| `v1-hybrid-code-delegation` (45 kasus) | 100,00% | 100,00% | 99,67% | 100,00% | 100,00% | 100,00% | 100,00% | 19,86s | \$0,00074 |
| **`v2-full-langgraph-reflection` (58 kasus)** | **100,00%** | **100,00%** | **99,05%** | **100,00%** | **100,00%** | **100,00%** | **100,00%** | **42,06s** | **\$0,00100** |

  - **Simulasi Multi-Turn (`openevals.simulators` + `AsyncSqliteSaver`):** **`5/5 PASS (100%)`** (`mt-01` s.d. `mt-05`).
- **Konsekuensi:** Akurasi nominal perhitungan pajak melonjak dari **57,14%** pada *Naive RAG* menjadi **100,00%** (selisih Rp 0 pada seluruh kasus numerik & kelayakan DTP), *groundedness* mencapai **100,00%**, ketepatan routing & trajectory naik dari **35,56%** ke **100,00%**, keamanan injeksi mencapai **100,00%**, dengan biaya rata-rata hanya **\$0,00100/turn** (20x lebih hemat dari batas anggaran \$0,02/turn).

---

## ADR-006: Antarmuka Hybrid FastAPI + Gradio 6.32 MCP Server, Keamanan Demo Publik 4 Lapis, Riwayat Chat Privat (`gr.BrowserState`), & 2-Job CI/CD Gate

- **Status:** Diterima
- **Konteks:** Aplikasi perlu melayani tiga tipe konsumen sekaligus dari satu proses ASGI ringan yang ramah kontainer 512 MB–1 GB: (1) pengguna akhir & rekruter di browser web, (2) integrasi klien eksternal via REST/SSE OpenAPI (`/docs`) serta *health probe* (`/health`, alias `/healthz`), dan (3) klien AI eksternal (**Claude Desktop / Cursor**) melalui protokol **MCP**. Sebagai demo publik di internet, aplikasi juga menghadapi risiko penyalahgunaan kuota LLM, kebocoran kunci API BYOK, potensi kebocoran riwayat percakapan antar pengunjung, serta regresi diam-diam saat kode diubah.
- **Keputusan:**
  1. **Single-Process Hybrid Server (`src/ui/api_server.py`):** Memasang UI Gradio 6.32 ke root `/` di atas FastAPI via `gr.mount_gradio_app(..., mcp_server=True)` dengan *lifespan manager* tunggal untuk *checkpointer* dan `StateGraph`.
  2. **Kebersihan Skema & Fast Path Remote MCP Server (`src/ui/mcp_tools.py` & `src/ui/gradio_app.py`):** Mengekspos awalnya **4 public MCP tools** (`hitung_pph21_ter`, `hitung_rekonsiliasi_desember`, `cek_kelayakan_dtp_2026`, `cari_pasal_pph21` — kemudian diperluas menjadi **6 public MCP tools** pada [ADR-010](#adr-010-perluasan-cakupan-pph-21-pegawai-tidak-tetap-pekerja-lepas--bukan-pegawai-freelancer-serta-klarifikasi-subjek-edukatif)) melalui `gr.api(..., api_visibility="public", queue=False)` sehingga berjalan lewat *in-process fast path* tanpa *HTTP loopback* ke `Host` eksternal (kebal terhadap *port-mapping* Docker & *reverse proxy* Cloud Run). Seluruh *callback* internal UI dikunci ke `api_visibility="private"` dengan nilai awal statis (`""`, `{}`, `[]`) pada `gr.State`/`gr.BrowserState`.
  3. **Riwayat Chat Privat Per-Browser (`src/ui/chat_history.py` + `gr.BrowserState`), KaTeX Non-Ambigu, & Push-Layout Sidebar:** Memilih `gr.BrowserState` (*localStorage* terisolasi per browser, maks 30 sesi, kunci enkripsi deterministik `BROWSER_STATE_SECRET` bertipe `SecretStr` agar riwayat bertahan lintas *scale-to-zero*/*redeploy*, serta hidrasi reaktif `demo.load` + `sessions_state.change`) dengan redaksi otomatis NIK/NPWP/API key sebelum disimpan. Selain itu, frontend KaTeX dibatasi pada delimiter non-ambigu (`$$`, `\[...\]`, `\(...\)`) dengan normalizer `format_markdown_for_ui()`, dan *sidebar* menggunakan CSS *push-layout* responsif di `<head>` (`LAYOUT_HEAD_HTML`) agar tidak pernah menimpa konten utama.
  4. **Hardening Keamanan 4 Lapis (`src/ui/rate_limiter.py`):** *Sliding-window IP rate limiter* (15 req/IP/jam kuota server demo; 60 req/IP/jam BYOK) dengan opsi `TRUST_PROXY_HEADERS=false` secara default agar tidak mudah di-spoof, `demo.queue(max_size=15, default_concurrency_limit=5)`, penyimpanan BYOK eksklusif di memori sesi tab `gr.State({})` (*zero-leak* ke disk/checkpoint/log) + penolakan eksplisit `HTTP 400` atas header BYOK tak valid, serta redaksi PII/secret melalui `safe_tracing_context()`.
  5. **CI/CD Quality Gate 2-Job (`.github/workflows/eval_ci.yml`):** Memisahkan **Job 1** (`ruff` ketat + **166** unit, kalender, red-team security, API, `pgvector`, deployment, & system-integrity test tanpa `.env`, biaya LLM \$0; otomatis terpicu pada setiap `push` ke `main`, `pull_request`, & `workflow_dispatch` sekaligus menjaga status badge CI tetap aktual) dari **Job 2** (`pytest -m langsmith` pada 17 kasus kritis `pajakai-golden-v1`; berjalan eksklusif pada `pull_request` same-repo & `workflow_dispatch`), serta mengunci GitHub Actions pada runtime native **Node 24** (`actions/checkout@v6`, `astral-sh/setup-uv` pinned SHA `v10.4.0`).
- **Konsekuensi:** Seluruh kanal (Web UI, REST/SSE API, & Remote MCP Server) berjalan harmonis dari satu *entrypoint* Uvicorn tanpa *build pipeline* frontend terpisah, terproteksi menyeluruh untuk demo publik, dan terjaga dari regresi kualitas lewat CI otomatis.

---

## ADR-007: Neon Free Postgres (`AsyncPostgresSaver`) vs Supabase Free / SQLite Lokal & Multi-Stage Non-Root Container di Google Cloud Run

- **Status:** Diterima
- **Konteks:** Kontainer *serverless* seperti **Google Cloud Run** bersifat *ephemeral* (*stateless*): berkas lokal `data/checkpoints.db` hilang setiap kali kontainer *scale-to-zero*, *restart*, atau *redeploy*. Di sisi lain, proyek menargetkan biaya \$0/bulan dengan persistensi *multi-turn* yang andal tanpa mengorbankan kecepatan *cold start* maupun keamanan kontainer.
- **Keputusan:**
  1. **Checkpointer Produksi — Neon Free Postgres (`AsyncPostgresSaver` + `AsyncConnectionPool`) vs Supabase Free / SQLite:**
     - Memilih **Neon Free Postgres** (`ap-southeast-1` Singapura) dibanding *Supabase Free* (yang menghentikan proyek secara permanen/manual-resume setelah 7 hari inaktif) maupun SQLite lokal (hilang saat kontainer *ephemeral* mati).
     - Memisahkan dua *connection string*: **`DATABASE_DIRECT_URL`** (non-pooled) khusus skrip migrasi DDL satu kali (`scripts/migrate_postgres.py`), dan **`DATABASE_URL`** (*pooled* PgBouncer) untuk runtime aplikasi.
     - Mengonfigurasi `AsyncConnectionPool(min_size=0, max_size=5, open=False, max_idle=240.0, check=AsyncConnectionPool.check_connection, kwargs={"autocommit": True, "prepare_threshold": 0})` agar ramah terhadap *auto-suspend* 5 menit (scale-to-zero) Neon sekaligus kompatibel dengan *transaction pooling* PgBouncer.
     - Menggunakan `resolve_checkpointer_backend()` agar lokal (`APP_ENV=development`) dan CI tetap memakai `AsyncSqliteSaver` secara instan tanpa bergantung pada jaringan database, sedangkan produksi (`APP_ENV=production` + `DATABASE_URL`) otomatis beralih ke `AsyncPostgresSaver` dan dipantau aktif lewat `GET /health` *(dengan alias internal `/healthz` karena Google Frontend Cloud Run mereservasi path eksternal `/healthz` pada domain `*.run.app`)*.
  2. **Containerization Multi-Stage Non-Root (`Dockerfile`, `.dockerignore`, `docker-compose.yml`):**
     - Memisahkan tahap *builder* (`ghcr.io/astral-sh/uv:python3.12-bookworm-slim` + `uv sync --frozen --no-dev`) dari tahap *runtime* (`python:3.12-slim-bookworm` + `libgomp1` untuk `faiss-cpu`), berjalan sebagai pengguna non-root `appuser` (UID `1000`).
     - Membundel hanya korpus runtime statis ~1,3 MB (`data/pajak.db` 92 KB + `data/faiss_index/` 1,2 MB) ke dalam *image* agar pencarian sub-milidetik tanpa biaya *vector DB* terpisah, sambil mengecualikan PDF mentah 8,6 MB, tes, dan rahasia lewat `.dockerignore`.
     - Menjalankan `exec uvicorn ... --port ${PORT:-8000} --proxy-headers --forwarded-allow-ips='*'` dengan `TRUST_PROXY_HEADERS=true` agar PID 1 menangani `SIGTERM` dengan *graceful shutdown* pool Neon, patuh terhadap `$PORT` dinamis Cloud Run, dan membaca IP pengunjung asli di belakang HTTPS *load balancer*.
  3. **Hosting Target — Google Cloud Run (`asia-east1` Tier 1 Always-Free / `--min-instances=0`, `--max-instances=1`, `--memory=1Gi`, `--concurrency=20`, `--timeout=60`, `--session-affinity`):**
     - Menggunakan region **Tier 1 (`asia-east1` Taiwan)** agar seluruh komputasi tercakup penuh dalam kuota Always-Free bulanan Cloud Run (180.000 vCPU-detik, 360.000 GiB-detik, 2 juta req/bulan) dengan latensi rendah dari Indonesia, serta *hard scaling ceiling* `max-instances=1` dan *Budget Alert* \$1/bulan (+ opsi *Automated Billing Kill-Switch*).
- **Konsekuensi:** Memori percakapan *multi-turn* bertahan 100% melintasi *container restart* dan *redeploy*, *image* Docker tetap ramping dan aman (*non-root*), serta aplikasi siap melayani trafik publik HTTPS pada \$0/bulan.

---

## ADR-008: Hardening Cybersecurity, Anti-Denial-of-Wallet, & Right-to-Erasure Sebelum Rilis Publik

- **Status:** Diterima
- **Konteks:** Demo AI publik yang terbuka di internet menghadapi ancaman spesifik selain injeksi SQL/prompt: *rate-limit bypass* lewat pemalsuan header `X-Forwarded-For`, eskalasi kuota BYOK palsu yang diam-diam menguras API key cadangan milik server, serangan *Denial-of-Wallet* terdistribusi (*botnet*) terhadap kredit GCP/LLM/Neon, *Reflected XSS* pada komponen HTML dinamis, OOM akibat struktur *cache* tanpa batas, serta manipulasi berkas biner/pickle (`data/pajak.db` & `data/faiss_index/index.pkl` — CWE-502).
- **Keputusan:**
  1. **Anti-Spoofing `X-Forwarded-For` (`src/ui/rate_limiter.py`):** Parsing IP dilakukan dari **kanan ke kiri** sejumlah `TRUST_PROXY_HOPS` (default `1` untuk Google Cloud Run GFE) dengan validasi ketat `ipaddress.ip_address()`, sehingga header palsu yang disisipkan penyerang di sisi kiri diabaikan sepenuhnya.
  2. **Isolasi Keras BYOK & Global Budget Cap (`src/config.py`, `src/ui/rate_limiter.py`, `src/ui/api_server.py`, `src/ui/gradio_app.py`):**
     - Kunci BYOK divalidasi format prefix (`AIza...` / `gsk_...`, min 20 karakter); ketika sesi BYOK aktif, `_build_tier_llm()` **dilarang keras** jatuh kembali (*fallback*) ke API key milik server untuk provider lain.
     - Menambahkan `GlobalBudgetRateLimiter` lintas seluruh IP non-BYOK (`120 req/jam` & `400 req/hari`) sehingga serangan botnet terdistribusi tidak pernah dapat menguras kuota LLM server, sambil tetap membiarkan pengguna BYOK beroperasi lancar.
  3. **ASGI Security Hardening Middleware & Cached `/health` (`src/ui/api_server.py`):**
     - Middleware ASGI murni (kompatibel penuh dengan SSE & WebSocket Gradio) menyuntikkan header keamanan OWASP (`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy`, `Permissions-Policy`, `HSTS` di produksi, `Cache-Control: no-store` di `/api/v1/*`), menolak payload raksasa (`64 KB` API/MCP & `512 KB` UI $\to$ HTTP `413`), dan menerapkan *burst limiter* per menit (`60/menit` MCP, `180/menit` HTTP umum).
     - `GET /health` (beserta alias kompatibel `/healthz`) meng-cache hasil probe SQLite + Neon Postgres `SELECT 1` selama 10 detik agar banjir probe tidak menguras kuota komputasi Neon Free; `ChatRequest.thread_id` divalidasi regex ketat (`^[A-Za-z0-9_-]{6,64}$`) dan error tak terduga disanitasi generik.
  4. **XSS Fix, Bounded Caches, & Right-to-Erasure (`src/ui/gradio_app.py`, `src/graph/workflow.py`, `src/rag/vector_store.py`, `src/ui/mcp_tools.py`, `src/tools/fx_api.py`):**
     - Memperbaiki *Reflected XSS* pada `_format_dtp_readout()` via `html.escape()` serta membersihkan judul riwayat sesi.
     - Membatasi seluruh *cache* in-memory (`SlidingWindowRateLimiter` maks `10.000` IP, `_QUERY_EMBED_CACHE` LRU maks `512` tanpa penulisan disk di produksi, `_FX_CACHE` maks `64`, & kueri MCP `cari_pasal_pph21` maks `300` karakter).
     - Menyinkronkan tombol **Hapus Sesi** / **Bersihkan** pada Sidebar dengan `delete_thread_checkpoint()` (`checkpointer.adelete_thread()` pada Neon Postgres & SQLite, dibatasi maks 30 sesi per aksi) untuk kepatuhan privasi *right-to-erasure* sekaligus menjaga kapasitas storage Neon 0,5 GB.
  5. **Keamanan Supply-Chain `data/pajak.db` & `data/faiss_index/index.pkl` (`Dockerfile`, `manifest.json`, `tests/test_system_integrity.py`):**
     - `data/pajak.db` (`94 KB`) terverifikasi aman di repositori publik karena 100% berisi 5 tabel regulasi resmi publik (0 PII, 0 rahasia, 0 *trigger*/*view*) dan divalidasi otomatis terhadap `data/seed_csv/*.csv`.
     - Verifikasi **SHA-256 checksum** pada `index.faiss` dan `index.pkl` dijalankan sebelum deserialisasi FAISS (mitigasi CWE-502), dan seluruh artefak aplikasi (`src/`, `prompts/`, `data/pajak.db`, `data/faiss_index/`) dikunci `root:root` *read-only* (`chmod -R a-w`) di `Dockerfile`.
- **Konsekuensi:** Seluruh celah kritis (*XFF bypass*, *BYOK server-key leak*, *Reflected XSS*, *OOM/disk DoS*, *Denial-of-Wallet* terdistribusi) tertutup secara terukur dan teruji otomatis oleh suite uji *red-team* sebelum *deployment* publik.

---

## ADR-009: Migrasi Semantic RAG ke Unified Neon PostgreSQL (`pgvector` HNSW + Stemmer Indonesia `tsvector` Hybrid RRF) & Strict Zero-FAISS Docker

- **Status:** Diterima (Memperbarui komponen *Semantic RAG* pada ADR-003 & kontainer pada ADR-007/ADR-008)
- **Konteks:** Pada iterasi awal (ADR-003), indeks *Semantic RAG* (305 *chunk*) dibundel sebagai berkas biner FAISS + `index.pkl` (`langchain-community`). Meskipun sudah diamankan lewat SHA-256 dan *read-only container*, pendekatan tersebut memiliki empat keterbatasan: (1) masih membutuhkan deserialisasi `pickle` (`allow_dangerous_deserialization=True`) serta ketergantungan C++ `faiss-cpu`/`libgomp1` dan `langchain-community` (*deprecated*); (2) BM25 hanya aktif sebagai *fallback* saat error, bukan *always-on Hybrid Search*, sehingga kasus *legal QA* bernuansa leksikal seperti THR non-Desember (`hp-18`) kurang optimal; (3) pembaruan regulasi PMK menuntut *rebuild & redeploy* kontainer Docker; dan (4) database **Neon Free Postgres** sebenarnya sudah aktif untuk *checkpointer* LangGraph dan secara native mendukung ekstensi **`pgvector`**.
- **Keputusan:**
  1. **Unified Neon PostgreSQL (`scripts/migrate_postgres.py`, `src/rag/pgvector_store.py`):**
     - Mengaktifkan ekstensi `CREATE EXTENSION IF NOT EXISTS vector;` pada database Neon yang sama (tetap memisahkan `data/pajak.db` SQLite *read-only* untuk isolasi *Structured RAG* `< 1 ms`), membentuk tabel `legal_chunks` (`embedding vector(768)` + `fts tsvector`) beserta indeks **HNSW (`vector_cosine_ops`)**, **GIN (`fts`)**, dan **B-tree (`regulasi`)**.
     - Menjalankan **Single-Roundtrip Hybrid Search + Reciprocal Rank Fusion (RRF, $k=60$)** dalam 1 kueri SQL CTE (`pgvector` HNSW Cosine + `tsvector` GIN `ts_rank_cd`) dengan *pre-filtering* metadata `WHERE regulasi` asli di database dan penalti ringan `Mukadimah`.
  2. **Normalisasi & Stemmer Bahasa Indonesia di Python (`src/rag/indonesian_fts.py`):**
     - Karena PostgreSQL standar tidak memiliki kamus Snowball Bahasa Indonesia (hanya `'simple'` yang rentan *morphology mismatch* dan *AND-trap* pada `plainto_tsquery`), seluruh teks regulasi & kueri dinormalisasi di Python menggunakan **`PySastrawi`** (algoritma Nazief-Adriani) + pembuangan *stopwords* Indonesia + *Protected Tax Lexicon* (`58_2023`, `168_2023`, `105_2025`, `TER`, `DTP`, `KLU`, `THR`) + ekspansi sinonim domain (`thr -> tunjang hari raya bonus`) + pembangun `to_tsquery('simple', ...)` berbasis operator **`|` (OR)** yang bebas galat sintaks.
  3. **Perlindungan Kuota Neon Free (`100 CU-Hours/Bulan`) & Degradasi 429:**
     - Membuka `psycopg_pool.ConnectionPool` khusus *retrieval* (serta `AsyncConnectionPool` *checkpointer*) dengan **`min_size=0`** dan `max_idle=240.0` + `prepare_threshold=0` agar tidak pernah menahan Neon tetap menyala saat *idle* (*auto-suspend* tetap bekerja normal).
     - Memasang **Bounded LRU + 5-Minute TTL Result Cache (`256` entri)** di RAM agar panggilan berulang *Starter Prompts* maupun MCP `cari_pasal_pph21` dijawab dari memori (`< 0,1 ms`) tanpa membangunkan Neon ataupun menghabiskan kuota Embedding API.
     - Saat Google Embedding API mengembalikan `429`, sistem otomatis beralih ke mode **`pgvector_fts_only`** di Neon tanpa error.
  4. **Strict Zero-FAISS & Zero-Pickle Production Container (`Dockerfile`, `pyproject.toml`, `data/legal_chunks.json`):**
     - Menghapus seluruh direktori usang `data/faiss_index/` (termasuk `index.pkl`), melepas `faiss-cpu`, `langchain-community`, `sqlalchemy`, serta `libgomp1` dari dependensi produksi dan memindahkan paket ingesti PDF offline (`pymupdf`, `langchain-text-splitters`) ke `[dependency-groups] dev` agar *image* Docker produksi ~35+ MB lebih ramping.
     - Pengembangan lokal & **Job 1 CI offline (\$0)** membaca 305 *chunk* teks UTF-8 murni di `data/legal_chunks.json` (0 `pickle`) dengan BM25 ter-stem `PySastrawi`, sementara produksi Cloud Run (`VECTOR_STORE_BACKEND=auto`) 100% menggunakan Neon `pgvector` dan dipantau aktif oleh `GET /health` (`vector_store_backend="pgvector"`, `vector_chunks=305`).
- **Konsekuensi:** Permukaan risiko **CWE-502 (*pickle deserialization*)** dihilangkan 100% dari repositori dan produksi, *image* Docker jauh lebih bersih & cepat dibangun, akurasi *retrieval* hukum leksikal+semantik meningkat lewat *Always-On Hybrid RRF*, dan regulasi baru di masa depan dapat diperbarui lewat `python -m src.rag.ingest_pdfs --push-pgvector` tanpa *redeploy* kontainer.

---

## ADR-010: Perluasan Cakupan PPh 21 Pegawai Tidak Tetap (Pekerja Lepas) & Bukan Pegawai (Freelancer) serta Klarifikasi Subjek Edukatif

- **Status:** Diterima
- **Konteks:** Pada versi awal, pertanyaan pekerja harian/lepas atau *freelancer* (mis. *"pegawai lepas/freelancer gaji Rp 210.000/hari"*) ditolak oleh `out_of_scope_node` karena ruang lingkup dibatasi khusus Pegawai Tetap. Padahal ketiga regulasi yang sudah diindeks (`PP 58/2023`, `PMK 168/2023`, `PMK 105/2025`) telah memuat aturan resmi lengkap untuk **Pegawai Tidak Tetap** (TER Harian Lampiran D, borongan/satuan, bulanan, dan DTP 2026 Pasal 4 ayat (3) batas ≤ Rp 500 rb/hari) maupun **Bukan Pegawai / Freelancer** (Pasal 12 ayat (3)–(4) & Pasal 16 ayat (3): 50% × Bruto Dasar × Tarif Progresif Pasal 17). Tantangan domain kritisnya: istilah sehari-hari *"pegawai lepas/freelancer"* menggabungkan dua subjek hukum dengan rumus pajak sangat berbeda (untuk Rp 210.000/hari: Rp 0 untuk Pegawai Tidak Tetap vs Rp 5.250 untuk Bukan Pegawai).
- **Keputusan:**
  1. **Structured SQL & Zero Re-Indexing Neon:** Menambahkan 1 tabel resmi `ter_daily_rates` (`data/seed_csv/ter_daily_rates.csv`, 2 lapisan dari PP 58/2023 Lampiran huruf D) ke `data/pajak.db` dan allowlist AST `sqlglot` di `src/rag/sql_engine.py`, serta memperkaya sinonim *query-time* di `src/rag/indonesian_fts.py` (`freelancer`, `lepas`, `harian`, `borongan`, `konsultan`) sehingga **tidak diperlukan re-embedding ulang 305 chunk Neon `pgvector` (\$0 API cost)**.
  2. **Kalkulator `Decimal` & Guardrail Tanpa PTKP:** Menambahkan `calculate_pph21_pegawai_tidak_tetap_harian()`, `calculate_pph21_bukan_pegawai()`, serta memperluas `evaluate_dtp_2026_eligibility()` (batas harian ≤ Rp 500.000/hari untuk Pegawai Tidak Tetap dan penolakan deterministik Pasal 4 ayat (1) untuk Bukan Pegawai). Router dan `_enforce_router_guardrails()` membebaskan kewajiban `status_ptkp` untuk skema harian/borongan dan Bukan Pegawai.
  3. **Klarifikasi Edukatif untuk Istilah Campuran (*Anti-Assumption*):** Ketika pengguna menggabungkan istilah *"pegawai lepas/freelancer"*, *guardrail* deterministik mengarahkan ke `clarify_node` sambil menjelaskan definisi hukum **Pegawai Tidak Tetap** (Pasal 1 angka 11) vs **Bukan Pegawai / Freelancer** (Pasal 1 angka 12) agar pengguna tidak bingung dengan terminologi pajak sebelum simulasi dihitung pada giliran berikutnya.
  4. **Paritas Penuh Web UI & Remote MCP:** Menambahkan Sub-Tab 4 (`4. Tidak Tetap & Freelancer`, `$0 LLM`) di Tab 2 Kalkulator Cepat lengkap dengan Kartu Slip Pajak Fintech & tombol *handoff* AI, serta mengekspor 2 *Public MCP Tools* baru (`hitung_pph21_pegawai_tidak_tetap`, `hitung_pph21_bukan_pegawai` — total **6 Public MCP Tools** ber-`queue=False`).
- **Konsekuensi:** PajakAI Copilot kini melayani seluruh spektrum **PPh 21 Orang Pribadi** utama tanpa menambah biaya infrastruktur atau risiko halusinasi numerik, dengan `golden_dataset.json` diperluas dari `45 → 55` kasus (29 kasus numerik selisih Rp 0).

---

## ADR-011: Tool Kalender Hari Kerja Deterministik (`stdlib calendar` + Katalog SKB 3 Menteri) & Guardrail Anti-Perkalian LLM

- **Status:** Diterima
- **Konteks:** Pada pengujian percakapan nyata (*"freelancer dengan gaji Rp 210.000/hari, 5 hari kerja/minggu, berapa gaji bersih bulan November 2026?"*), teridentifikasi celah bahwa tanpa tool kalender Python, LLM di `router_node` sempat membuang informasi bulan & jadwal kerja mingguan, lalu pada giliran lanjutan menebak jumlah hari kerja (`21`) serta mengalikan `21 × 210.000` secara mental sebelum memanggil kalkulator Python. Di sisi lain, API tanggal merah gratis seperti `Nager.Date` tidak mendukung Indonesia (`ID`), sedangkan *scraper* komunitas tidak memiliki SLA produksi. Selain itu, pekerja harian dengan jadwal 5 hari/minggu yang menyebut dirinya *"freelancer"* sering kali secara hukum termasuk **Pegawai Tidak Tetap** (*Pasal 1 angka 11 PMK 168/2023*, PPh 21 `Rp 0` untuk `≤ Rp 450.000/hari`), bukan **Bukan Pegawai** (`Rp 110.250`).
- **Keputusan:**
  1. **Kalender Deterministik Tanpa API Pihak Ketiga (`src/tools/calendar_utils.py`):** Menggunakan Python stdlib `calendar.Calendar().itermonthdays2()` (0 dependensi eksternal, otomatis akurat pada tahun kabisat seperti Februari 2028) dan zona waktu WIB (`UTC+7`, bebas ketergantungan `tzdata`) dipadukan dengan katalog terkurasi **Hari Libur Nasional resmi SKB 3 Menteri RI (2025 & 2026, 17 tanggal merah/tahun)**. Secara default, sistem menghitung hari kerja terjadwal (`5`/`6`/`7` hr/mgg atau libur kustom) tanpa memotong tanggal merah otomatis, sambil menampilkan catatan daftar tanggal merah di bulan tersebut (dan tidak menghitung ganda tanggal merah yang jatuh di akhir pekan seperti 31 Mei 2026) serta langsung memotongnya bila pengguna meminta *"potong tanggal merah"*. Untuk tahun di luar katalog (2027+), sistem jujur menandai `katalog_libur_tersedia=False`.
  2. **Guardrail Anti-Perkalian di Router & Audit Kalender di Reflector (`src/graph/nodes.py`, `prompts/router.md`):** `router_node` menerima 1 baris konteks tanggal WIB hari ini (untuk *"bulan ini"/"bulan depan"*) dan dilarang keras menghitung jumlah hari kerja maupun mengalikan `tarif_harian × hari_kerja`. `_enforce_router_guardrails()` menyelamatkan tarif harian mentah, bulan/tahun, pola hari kerja/minggu, absen, dan bendera libur nasional sebelum `code_delegation_node` mengeksekusi `resolve_working_days_in_month()` + `calculators.py`. `reflector_node` mengaudit kehadiran angka hari kerja, total bruto, *take-home pay*, dan catatan perbandingan subjek.
  3. **Penjelasan Gamblang Pembanding Subjek Pajak (`src/tools/calculators.py`):** Saat *"freelancer"* digabung dengan tarif harian dan jadwal kerja bulanan/mingguan, `calculate_pph21_bukan_pegawai()` menghitung langsung hasil Bukan Pegawai pada giliran pertama **sekaligus** menghitung angka pembanding deterministik Pegawai Tidak Tetap (*TER Harian*) lewat Python `Decimal` beserta panduan praktis mengecek kontrak & Bukti Potong PPh 21.
  4. **Paritas UI & MCP (`src/ui/gradio_app.py`, `src/ui/theme.py`, `src/ui/mcp_tools.py`):** Menampilkan baris transparan `Kalender Hari Kerja (Python calendar)` di Accordion AI Chat, menambahkan toggle kalender bulan + preset `Freelancer Nov 2026 (210 rb/hr)` di Sub-Tab 4 (`$0 LLM`), serta menambahkan parameter kalender opsional pada 2 MCP tool yang sudah ada (menjaga jumlah **6 Public MCP Tools** tetap ringkas).
- **Konsekuensi:** Pertanyaan gaji harian→bulanan langsung dijawab akurat pada giliran pertama dengan **0% tebakan kalender/perkalian LLM** (`< 0,1 ms`, \$0 biaya API eksternal), dataset evaluasi berkembang ke **`58` kasus** (`32` numerik terverifikasi selisih Rp 0; `17` CI subset), dan pengguna awam mendapat kejelasan penuh mengenai perbedaan pajak Bukan Pegawai vs Pegawai Tidak Tetap.


