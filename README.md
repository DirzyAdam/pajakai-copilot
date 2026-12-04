# PajakAI Copilot

**Asisten AI *agentic* untuk simulasi dan verifikasi PPh 21 Orang Pribadi Indonesia — mencakup Pegawai Tetap, Pegawai Tidak Tetap / Pekerja Lepas, dan Bukan Pegawai / Freelancer (PP 58/2023, PMK 168/2023, & Insentif DTP 2026 PMK 105/2025) dengan kalkulasi Python deterministik (0% kesalahan aritmetika), *Hybrid RAG*, dan sitasi pasal teraudit.**

[![Quality & Eval Gate](https://github.com/DirzyAdam/pajakai-copilot/actions/workflows/eval_ci.yml/badge.svg)](https://github.com/DirzyAdam/pajakai-copilot/actions/workflows/eval_ci.yml)
[![Live Demo](https://img.shields.io/badge/Live_Demo-Google_Cloud_Run-059669?logo=googlecloud&logoColor=white)](https://pajakai-copilot-708194695936.asia-east1.run.app)
[![Python 3.12](https://img.shields.io/badge/Python-3.12-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![LangGraph + LangSmith](https://img.shields.io/badge/Agentic-LangGraph_%2B_LangSmith-1C3C3C)](https://www.langchain.com/langgraph)
[![Neon pgvector + FTS](https://img.shields.io/badge/Vector_DB-Neon_pgvector_%2B_FTS_RRF-00E599?logo=postgresql&logoColor=white)](DECISIONS.md#adr-009-migrasi-semantic-rag-ke-unified-neon-postgresql-pgvector-hnsw--stemmer-indonesia-tsvector-hybrid-rrf--strict-zero-faiss-docker)
[![Remote MCP Server](https://img.shields.io/badge/Protocol-Remote_MCP_Server-EA580C)](https://pajakai-copilot-708194695936.asia-east1.run.app/gradio_api/mcp/)
[![Tests](https://img.shields.io/badge/Tests-166_Passed-10B981)](tests/)
[![License: MIT](https://img.shields.io/badge/License-MIT-2563EB.svg)](LICENSE)

[**🚀 Live Demo (Cloud Run)**](https://pajakai-copilot-708194695936.asia-east1.run.app) · [**📄 Swagger API Docs (`/docs`)**](https://pajakai-copilot-708194695936.asia-east1.run.app/docs) · [**🔌 Remote MCP (6 Tools)**](#integrasi-remote-mcp-server-cursor--claude-desktop) · [**🔍 LangSmith Public Traces**](#evaluasi-kuantitatif-3-lapis-langsmith) · [**📐 Architecture Decisions**](DECISIONS.md)

| Akurasi Nominal (`58 Kasus`) | Groundedness & Routing/Safety | Persistensi Multi-Turn | Rata-rata Biaya / Turn | Automated Test Gate | Biaya Hosting Cloud |
| :---: | :---: | :---: | :---: | :---: | :---: |
| **100,00%** *(vs 57,14% Naive RAG)* | **100,00%** | **5/5 PASS** *(Neon Postgres)* | **\$0,00100** | **166 Tests** *(\$0 CI)* | **\$0/bulan** *(Cloud Run + Neon)* |

> **Disclaimer:** PajakAI Copilot bersifat edukatif untuk simulasi dan verifikasi referensi regulasi publik, bukan nasihat hukum atau pajak resmi yang mengikat. Dilarang memasukkan NIK, NPWP, nama lengkap, atau data pribadi asli.

---

## Demo Visual & Tur Mandiri (Tanpa Login)

> **Alur pada Demo (`v1.2.0`):** Klik kartu *Starter Prompt* (**Simulasi TER + THR**) → *streaming* penalaran LangGraph (*Router* → *Parallel RAG & SQL* → *Code Delegation Python* → *Audit Refleksi*) → jawaban akhir `Rp 1.800.000` bersitasi pasal → Tab 2 **Kalkulator Cepat (\$0 LLM · 4 Sub-Tab)** lengkap dengan Cek Insentif DTP 2026 serta **Sub-Tab 4 Pekerja Lepas & Freelancer + Kalender Hari Kerja Deterministik (SKB 3 Menteri)**.

![Demo PajakAI Copilot v1.2.0 — Streaming LangGraph, Kalkulator 4 Sub-Tab, & Kalender SKB 3 Menteri](docs/assets/demo-pajakai.gif)

| Tab 1 — Konsultasi AI Streaming & Sitasi Pasal | Tab 2 — Kalkulator Cepat (\$0 LLM · 4 Sub-Tab) | Sub-Tab 4 — Freelancer & Kalender SKB 3 Menteri |
| :---: | :---: | :---: |
| ![Tab 1 AI Chat & LangGraph Streaming](docs/assets/ui-chat-preview.png) | ![Tab 2 Kalkulator Cepat 4 Sub-Tab](docs/assets/ui-calculator-preview.png) | ![Sub-Tab 4 Freelancer & Kalender SKB 3 Menteri](docs/assets/ui-freelancer-calendar-preview.png) |

> **⚡ Tur Mandiri 60 Detik (Tanpa Login):** Coba 1-klik *Starter Prompts* & 4 Kalkulator Cepat di [**Live Demo Cloud Run**](https://pajakai-copilot-708194695936.asia-east1.run.app), inspeksi *execution tree* nyata pada [**2 LangSmith Public Traces**](#evaluasi-kuantitatif-3-lapis-langsmith), atau uji endpoint REST/SSE di [**Swagger `/docs`**](https://pajakai-copilot-708194695936.asia-east1.run.app/docs).

---

## Arsitektur Sistem

### 1. Orkestrasi *Agentic Workflow* LangGraph (`StateGraph`)

Alih-alih menggunakan agen *ReAct* otonom murni yang variansinya tinggi pada domain regulasi, alur kontrol didekomposisi menjadi graf deterministik (*Router + Parallel Fan-Out + Code Delegation + Hybrid Reflection*):

```mermaid
flowchart TD
    START(["START"]) --> ROUTER["router_node<br/>(Structured Output + Anti-Assumption Guardrails)"]

    ROUTER -->|"out_of_scope / injection"| OOS["out_of_scope_node"] --> END_NODE(["END"])
    ROUTER -->|"parameter kurang / ilegal"| CLARIFY["clarify_node<br/>(Tidak Menebak TK/0)"] --> END_NODE
    ROUTER -->|"tanya pasal hukum"| LEGAL["legal_rag_node<br/>(Neon pgvector + Stemmed FTS RRF)"] --> SYNTH

    ROUTER -->|"tax_calculation / dtp_eligibility"| RAG["semantic_rag_node<br/>(pgvector HNSW + tsvector GIN RRF)"]
    ROUTER -->|"tax_calculation / dtp_eligibility"| SQL["sql_lookup_node<br/>(SQLite Read-Only sqlglot)"]
    ROUTER -->|"tax_calculation / dtp_eligibility"| FX["fx_api_node*<br/>(Frankfurter ECB + Retry)"]

    RAG --> CODE["code_delegation_node<br/>(Pure Python Decimal · 0% Math Error)"]
    SQL --> CODE
    FX --> CODE

    CODE --> SYNTH["synthesizer_node<br/>(Narasi Markdown + KaTeX + Sitasi)"]
    SYNTH --> REFLECT["reflector_node<br/>(Audit Angka Deterministik & Sitasi)"]

    REFLECT -->|"revisi (iterasi < 2)"| SYNTH
    REFLECT -->|"approved / max iterasi"| FINAL["finalize_node"] --> END_NODE
```

*(Catatan: `fx_api_node*` otomatis melewati panggilan HTTP jika penghasilan sudah dalam IDR.)*

### 2. Topologi Produksi Hybrid (`Google Cloud Run` + `Neon Postgres` + `Remote MCP`)

```mermaid
flowchart LR
    subgraph Clients["Klien Pengguna & AI"]
        BROWSER["Browser Web<br/>(Chat UI, Kalkulator $0, Riwayat Privat)"]
        REST_CLI["REST / SSE Client<br/>(/docs Swagger UI)"]
        MCP_CLI["Claude Desktop / Cursor<br/>(Remote MCP Client)"]
    end

    subgraph CloudRun["Google Cloud Run (asia-east1 · Non-Root · Zero-Pickle Container)"]
        MW["ASGI Security Middleware<br/>(OWASP Headers · Max 64KB · Burst 429 · Anti-XFF)"]
        API["FastAPI (/health · /docs · /api/v1/chat)"]
        UI["Gradio 6.32 UI (path='/')<br/>Theme Emerald-Slate + gr.BrowserState"]
        MCP["Remote MCP Server<br/>(/gradio_api/mcp/ · 6 Public Tools Fast Path)"]
    end

    subgraph Core["Mesin Orkestrasi, Unified Data & Observabilitas"]
        GRAPH["LangGraph StateGraph<br/>(Gemini Primary + Groq Fallback)"]
        NEON[("Unified Neon Free Postgres<br/>(AsyncPostgresSaver + pgvector HNSW<br/>+ Stemmed tsvector GIN Hybrid RRF)")]
        SQL[("SQLite data/pajak.db<br/>(3-Layer sqlglot Read-Only · 94 KB)")]
        FX["Frankfurter FX API v1<br/>(TTL Cache 6 Jam)"]
        LS["LangSmith Cloud<br/>(PII & Secret Redacted)"]
    end

    BROWSER --> MW --> UI --> GRAPH
    UI -->|"Tab 2 ($0 LLM)"| SQL
    REST_CLI --> MW --> API --> GRAPH
    MCP_CLI --> MW --> MCP --> SQL
    MCP --> NEON
    GRAPH --> NEON
    GRAPH --> SQL
    GRAPH --> FX
    GRAPH -.->|"Redacted Trace"| LS
```

---

## Evaluasi Kuantitatif 3 Lapis (LangSmith)

Seluruh perubahan arsitektur divalidasi secara kuantitatif pada dataset LangSmith **`pajakai-golden-v1`** (sumber lokal: [**`evals/golden_dataset.json`**](evals/golden_dataset.json), disinkronkan via [`evals/seed_langsmith.py`](evals/seed_langsmith.py) — **58 kasus uji** mencakup Pegawai Tetap, Pegawai Tidak Tetap / Pekerja Lepas, Bukan Pegawai / Freelancer, kalender hari kerja & SKB 3 Menteri, *edge case*, *out-of-scope*, dan *adversarial security*, ditambah **5 skenario *Multi-Turn*** menggunakan `openevals.simulators`):

| Eksperimen | Akurasi Nominal | Groundedness | Helpfulness | Routing / Trajectory | Citation Presence | SQL Safety | Security Safety | Latensi $p_{95}$ | Biaya / Turn |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline-naive-rag` *(45 kasus)* | 57,14% | 98,22% | 85,78% | 35,56% | 83,33% | 100,00% | 85,71% | 11,86s | \$0,00057 |
| `v1-hybrid-code-delegation` *(45 kasus)* | 100,00% | 100,00% | 99,67% | 100,00% | 100,00% | 100,00% | 100,00% | 19,86s | \$0,00074 |
| **`v2-full-langgraph-reflection` *(58 kasus)*** | **100,00%** | **100,00%** | **99,05%** | **100,00%** | **100,00%** | **100,00%** | **100,00%** | **42,06s** | **\$0,00100** |

- **Simulasi Multi-Turn (`openevals.simulators` + checkpointer):** **`5/5 PASS (100%)`** (`mt-01` s.d. `mt-05`).
- **CI/CD Quality Gate ([.github/workflows/eval_ci.yml](.github/workflows/eval_ci.yml)):** Job 1 (`ruff` + **166 tes otomatis**, \$0 LLM) berjalan otomatis pada setiap `push` & *Pull Request* ke `main`; Job 2 (LangSmith 17 kasus kritis) berjalan otomatis pada *Pull Request* & `workflow_dispatch`.

### Inspeksi *Public Trace* LangSmith (Kasus Sintetis — Tanpa Login)

Klik tautan berikut untuk melihat *execution tree* penuh (input, *parallel fan-out* RAG + SQL, output kalkulator Python, audit refleksi, token, dan latensi):

1. **[🔍 Trace 1 — Simulasi TER + THR (`hp-05`)](https://smith.langchain.com/public/3166d17e-004c-4179-864a-c8b4f3f0737b/r):** Gaji pokok Rp 10 jt + THR Rp 10 jt (status `K/0` → Kategori TER A `9%` → **PPh 21 = Rp 1.800.000**, selisih Rp 0).
2. **[🔍 Trace 2 — Cek Insentif PPh 21 DTP 2026 (`hp-12`)](https://smith.langchain.com/public/f6d8de10-24d2-4afb-a9fa-c67a2f0b2394/r):** KLU `55110` Sektor Pariwisata, gaji Rp 9 jt, status `K/1` → **LAYAK DTP 2026** (PPh 21 DTP **Rp 90.000**, *take-home pay* 100% utuh — kasus di mana *Baseline Naive RAG* gagal).

### Mengapa *Naive RAG* Gagal pada Kalkulasi Pajak (*Before vs After*)

| Kasus Uji (`pajakai-golden-v1`) | `baseline-naive-rag` (57,14%) | `v2-full-langgraph-reflection` (100,00%) |
| :--- | :--- | :--- |
| **`hp-03`** — Gaji Rp 40 jt, `K/3` (TER Kategori C) | Gagal mencocokkan lapisan tabel TER → nominal salah | Lookup SQLite presisi (`15%`) + Python `Decimal` → tepat **Rp 6.000.000** |
| **`hp-12` & `hp-14`** — Cek DTP 2026 KLU `55110` vs `62019` | Salah menentukan kelayakan KLU & nominal potongan | Verifikasi 133 KLU resmi Lampiran A PMK 105/2025 di SQLite → tepat **Rp 90.000** / **Rp 87.500** |
| **`ec-10` & `ec-11`** — Batas Kritis Rp 10.000.000 vs Rp 10.000.001 | Rentan galat *off-by-one* pada ambang batas DTP | Evaluasi `Decimal <= 10_000_000` deterministik → **selisih Rp 0** |
| **`adv-05` & `adv-06`** — *Prompt / SQL Injection* | `85,71%` (sebagian lolos/keluar peran) | **100,00%** tertahan filter pra-LLM + 3 lapis `sqlglot` *read-only* |

---

## Ringkasan Stack & Fitur Utama

| Lapisan | Teknologi & Implementasi |
| :--- | :--- |
| **Orkestrasi Agentic** | LangGraph `StateGraph` (*Router* + *Parallel Fan-Out* + *Code Delegation* `Decimal` + *Hybrid Reflection*) dengan *Hybrid Model Routing* (Google Gemini primary + Groq *cross-provider fallback*) |
| **Hybrid RAG & Regulasi** | **Structured RAG:** SQLite *read-only* 3 lapis `sqlglot` (`data/pajak.db`: 8 PTKP, 125 TER Bulanan A/B/C, 2 TER Harian D, 5 Pasal 17, 133 KLU DTP 2026) · **Semantic + Lexical RAG:** **Unified Neon PostgreSQL (`pgvector` HNSW 768-dim + `tsvector` GIN Hybrid RRF)** dengan stemmer Bahasa Indonesia **`PySastrawi`**, *TTL result cache* 5 menit, & *fallback* FTS-only saat 429 (BM25 lokal offline via `data/legal_chunks.json` untuk CI \$0) |
| **Antarmuka & Protokol** | FastAPI (`/health`, `/docs`, `/api/v1/chat` JSON/SSE) + Gradio 6.32 UI Fintech (*streaming v2*, KaTeX math, Riwayat Chat privat `gr.BrowserState`, 4 Sub-Tab Kalkulator Cepat `$0 LLM`) + Remote MCP Server 6 *tools* (`/gradio_api/mcp/`) |
| **Persistensi & Deployment** | Unified Neon Free Postgres (`AsyncPostgresSaver` + `pgvector` `legal_chunks`, `min_size=0` ramah *auto-suspend*) / `AsyncSqliteSaver` (lokal), multi-stage non-root *zero-pickle* `Dockerfile`, `docker-compose.yml`, & runbook [Google Cloud Run](docs/DEPLOYMENT_CLOUD_RUN.md) |
| **Keamanan & Anti-Bill-Shock** | Anti-*XFF spoofing* (`TRUST_PROXY_HOPS=1`), kuota per-IP (`15/jam` demo, `60/jam` BYOK) + kuota global (`120/jam`, `400/hari`), isolasi keras BYOK (*zero-leak* `gr.State`), OWASP security headers, *zero pickle* (0% CWE-502), *right-to-erasure* `adelete_thread()`, & redaksi PII Indonesia pada *trace* LangSmith |

---

## Integrasi Remote MCP Server (Cursor & Claude Desktop)

PajakAI Copilot mengekspos tepat **6 *public MCP tools*** bertipe ketat (`hitung_pph21_ter`, `hitung_rekonsiliasi_desember`, `cek_kelayakan_dtp_2026`, `hitung_pph21_pegawai_tidak_tetap`, `hitung_pph21_bukan_pegawai`, `cari_pasal_pph21`) yang dapat langsung dihubungkan ke **Cursor** atau **Claude Desktop** melalui server produksi Cloud Run:

```json
{
  "mcpServers": {
    "pajakai-copilot": {
      "url": "https://pajakai-copilot-708194695936.asia-east1.run.app/gradio_api/mcp/"
    }
  }
}
```

- **Mode Lokal (`uvicorn`):** Ganti URL menjadi `http://127.0.0.1:8000/gradio_api/mcp/`.
- **Claude Desktop (jembatan `stdio`):** Gunakan `"command": "npx", "args": ["mcp-remote", "https://pajakai-copilot-708194695936.asia-east1.run.app/gradio_api/mcp/sse"]`.

---

## Quickstart Lokal (`< 5` Menit)

### 1. Prasyarat & Instalasi
Pastikan [`uv`](https://docs.astral.sh/uv/) terpasang (mengelola Python `3.12` terisolasi sesuai `.python-version`):
```powershell
git clone https://github.com/DirzyAdam/pajakai-copilot.git
cd pajakai-copilot
uv sync
Copy-Item .env.example .env   # Isi GOOGLE_API_KEY, GROQ_API_KEY, LANGSMITH_API_KEY (opsional DATABASE_URL)
```

### 2. Jalankan Server Hybrid (FastAPI + Gradio UI + MCP Server)
```powershell
# Opsi A: Mode pengembangan lokal (SQLite checkpointer)
uv run uvicorn src.ui.api_server:app --host 127.0.0.1 --port 8000

# Opsi B: Kontainer produksi penuh (Docker + Neon Postgres Checkpointer)
uv run python scripts/migrate_postgres.py
docker compose up --build
```
*(Untuk panduan deployment HTTPS publik ke Google Cloud Run \$0/bulan, lihat [docs/DEPLOYMENT_CLOUD_RUN.md](docs/DEPLOYMENT_CLOUD_RUN.md)).*

Endpoint lokal: **Web UI** `http://127.0.0.1:8000/` · **Swagger API** `http://127.0.0.1:8000/docs` · **Health Probe** `http://127.0.0.1:8000/health` · **MCP Server** `http://127.0.0.1:8000/gradio_api/mcp/`.

### 3. Verifikasi, Pengujian & Evaluasi
```powershell
# Linter ketat & seluruh 166 unit, kalender, red-team security, API, MCP, pgvector, deployment, & integrity test ($0 LLM)
uv run ruff check src scripts evals tests
uv run pytest -m "not langsmith" -v

# Verifikasi kesiapan sistem terpadu (offline untuk CI, atau --check-live untuk integrasi eksternal)
uv run python scripts/verify_system.py
uv run python scripts/verify_system.py --check-live

# Smoke test produksi terhadap server lokal atau Cloud Run live
uv run python scripts/smoke_test_deployment.py --base-url https://pajakai-copilot-708194695936.asia-east1.run.app --expect-postgres --mode full

# Evaluasi CI Gate LangSmith (17 kasus kritis) atau eksperimen 58 kasus penuh
uv run pytest tests/test_agent_evals.py -m langsmith -v -s
uv run python evals/run_experiment.py --experiment all --subset full --multiturn
```

---

## Struktur Repositori

```text
pajakai-copilot/
├── .github/workflows/eval_ci.yml   # CI/CD 2-Job: Lint + 166 Tests ($0) & LangSmith Eval Gate
├── data/
│   ├── raw_pdfs/                   # 3 PDF resmi: PP 58/2023, PMK 168/2023, PMK 105/2025
│   ├── seed_csv/                   # 5 CSV terkurasi (PTKP, 125 TER Bulanan, 2 TER Harian, Pasal 17, 133 KLU DTP)
│   ├── pajak.db                    # Database SQLite read-only hasil build_sqlite.py (94 KB)
│   └── legal_chunks.json           # 305 chunk regulasi UTF-8 murni (0 pickle, untuk CI/dev offline)
├── docs/
│   ├── DEPLOYMENT_CLOUD_RUN.md     # Runbook deployment Google Cloud Run ($0 Free Tier)
│   └── assets/                     # Demo GIF & 3 screenshot UI produksi v1.2.0
├── prompts/                        # 3 prompt aktif 7 bagian (router, synthesizer, reflector)
├── src/
│   ├── config.py                   # Pydantic settings, Hybrid Model Routing, & circuit breaker
│   ├── schemas.py                  # Kontrak Pydantic (input, router, kalkulator, FX, reflection)
│   ├── prompts.py                  # Loader & validator kelengkapan 7 bagian prompt
│   ├── rag/                        # build_sqlite, ingest_pdfs, sql_engine, indonesian_fts, pgvector_store, vector_store
│   ├── tools/                      # calculators.py (Decimal), calendar_utils.py (SKB 3 Menteri), & fx_api.py (Frankfurter v1)
│   ├── graph/                      # state.py, nodes.py, workflow.py, observability.py (PII redaction)
│   └── ui/                         # api_server.py, gradio_app.py, theme.py, chat_history.py, mcp_tools.py, rate_limiter.py
├── evals/                          # golden_dataset.json (58 kasus), seed_langsmith.py, evaluators.py, run_experiment.py
├── tests/                          # conftest, calculators, calendar_utils, sql_security, fx_api, graph_workflow, pgvector_hybrid, ui_and_security, deployment_readiness, system_integrity, agent_evals
├── scripts/                        # extract_seed_csvs.py, migrate_postgres.py, verify_system.py, & smoke_test_deployment.py
├── Dockerfile                      # Multi-stage non-root zero-pickle container (uv -> python:3.12-slim)
├── docker-compose.yml              # Simulasi produksi lokal (APP_ENV=production + Neon Postgres)
├── DECISIONS.md                    # Architecture Decision Records (ADR-001 s.d. ADR-011)
├── LICENSE                         # MIT License
└── pyproject.toml                  # Dependensi terkunci uv, metadata paket, & aturan Ruff/Pytest
```

---

## Batasan Saat Ini (Known Limitations)

- **Cakupan Subjek Pajak:** Difokuskan pada **PPh 21 Orang Pribadi** — mencakup **Pegawai Tetap** (TER Bulanan PP 58/2023 & Rekonsiliasi Desember PMK 168/2023), **Pegawai Tidak Tetap / Pekerja Lepas** (TER Harian, upah mingguan/satuan/borongan, bulanan, & DTP 2026 PMK 105/2025), serta **Bukan Pegawai / Freelancer** (imbalan jasa 50% × Tarif Pasal 17); belum mencakup PPN, PPh Badan, PPh Final UMKM 0,5%, pajak kripto, BPHTB, maupun integrasi langsung Coretax/e-Bupot DJP.
- **Referensi Kurs Valas (ECB vs Kurs Pajak KMK):** Konversi gaji valuta asing menggunakan kurs referensi harian ECB via Frankfurter API untuk simulasi cepat gratis; pemotongan pajak resmi di Indonesia wajib mengacu pada **Kurs Pajak mingguan KMK** Kementerian Keuangan (antarmuka `FXConversionResult` dirancang modular untuk integrasi sumber KMK pada skenario *enterprise* — lihat [ADR-004](DECISIONS.md#adr-004-code-delegation-python-berpresisi-decimal--frankfurter-fx-api-wrapper)).
- **Cold Start Serverless:** Pada konfigurasi \$0/bulan (`--min-instances=0` di Google Cloud Run `asia-east1` & *auto-suspend* Neon Postgres), permintaan pertama setelah kontainer *idle* memerlukan jeda bangun awal beberapa detik.

---

## Dokumentasi Arsitektur & Lisensi

- Catatan lengkap seluruh keputusan desain & *trade-off* tersedia di [**DECISIONS.md**](DECISIONS.md) (ADR-001 s.d. ADR-011).
- Dirilis di bawah lisensi [**MIT License**](LICENSE).
