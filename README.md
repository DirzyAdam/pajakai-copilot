# PajakAI Copilot

Asisten AI *agentic* untuk simulasi dan verifikasi **PPh 21 Pegawai Tetap Indonesia** (**PP 58/2023**, **PMK 168/2023**, & **Insentif PPh 21 DTP 2026 PMK 105/2025**) dengan kalkulasi Python deterministik (0% kesalahan aritmetika), *Hybrid RAG* (FAISS + SQLite *read-only* `sqlglot` + *fallback* BM25 lokal), konversi kurs otomatis (Frankfurter API), audit sitasi pasal (*Reflection*), **Riwayat Chat privat per-browser**, serta **Remote MCP Server** untuk Claude Desktop & Cursor.

> **Disclaimer:** PajakAI Copilot bersifat edukatif untuk simulasi dan verifikasi referensi regulasi publik, bukan nasihat hukum atau pajak resmi yang mengikat. Dilarang memasukkan NIK, NPWP, nama lengkap, atau data pribadi asli.

---

## Status Pengembangan

- [x] **Fase 0:** Persiapan Lingkungan (`uv` + Python 3.12), Tech Stack (Gemini + Groq), & Struktur Repositori Modular
- [x] **Fase 1:** Kurasi Data Regulasi (PP 58/2023, PMK 168/2023, PMK 105/2025), *Hybrid RAG* (SQLite `sqlglot` + FAISS 305 chunk), & *Golden Dataset* LangSmith (`pajakai-golden-v1`, 45 kasus)
- [x] **Fase 2:** Prompt Modular 7 Bagian (`prompts/*.md`), Skema Pydantic (`src/schemas.py`), Kalkulator Deterministik (`src/tools/calculators.py`), & Frankfurter FX Wrapper (`src/tools/fx_api.py`)
- [x] **Fase 3:** Orkestrasi LangGraph (`StateGraph` + *Parallel Fan-Out* + *Hybrid Reflection* + *Checkpointer*) & Evaluasi 3 Lapis LangSmith (45 kasus × 3 eksperimen + 5 skenario *Multi-Turn*)
- [x] **Fase 4:** Antarmuka Hybrid (FastAPI + Gradio 6.32 UI Fintech + Riwayat Chat Privat + MCP Server 4 Tools), Hardening Keamanan 4 Lapis, & CI/CD Quality Gate (`.github/workflows/eval_ci.yml`)
- [ ] **Fase 5:** Containerization, Neon Postgres Checkpointer, & Cloud Deployment
- [ ] **Fase 6:** Packaging Portofolio & Peluncuran

---

## Fitur Utama

- **💬 Konsultasi & Simulasi AI (LangGraph Streaming v2):** Panel *accordion* langkah penalaran *real-time* (Router $\to$ Parallel RAG/SQL/FX $\to$ Code Delegation Python $\to$ Audit Refleksi), 4 kartu *Starter Prompts*, tombol *Stop* streaming, dan dukungan *multi-turn* yang tidak pernah menebak status PTKP secara diam-diam.
- **🕒 Riwayat Chat Privat Per-Browser (`gr.BrowserState`):** Tersimpan otomatis di *localStorage* masing-masing browser (maks 30 sesi) dengan redaksi otomatis NIK/NPWP/API key sehingga percakapan antar pengunjung demo publik tidak pernah saling terlihat, dan terhubung langsung ke `thread_id` LangGraph.
- **🧮 Kalkulator Cepat (\$0 LLM, `< 10 ms`):** Simulasi TER Bulanan (PP 58/2023), Cek Kelayakan Insentif DTP 2026 (133 kode KLU *click-to-pick* PMK 105/2025), dan Rekonsiliasi Desember Pasal 17 UU HPP dengan Slip Pajak visual, batang proporsi Take-Home Pay vs PPh 21, serta tombol **1 klik *handoff* ke AI Chat**.
- **🔌 Remote MCP Server (`/gradio_api/mcp/`):** Mengekspos tepat 4 *tool* perpajakan Indonesia bertipe ketat (`hitung_pph21_ter`, `hitung_rekonsiliasi_desember`, `cek_kelayakan_dtp_2026`, `cari_pasal_pph21`) untuk **Cursor** & **Claude Desktop**.
- **🛡️ Hardening Keamanan Demo Publik 4 Lapis:** *Sliding-window IP rate limiter* (15 req/IP/jam demo; 60 req/IP/jam BYOK), *queue cap* (`max_size=15`, `concurrency=5`), BYOK *zero-leak* (hanya di memori sesi tab `gr.State`), 3 lapis proteksi SQL *read-only* `sqlglot`, dan redaksi PII Indonesia otomatis pada *trace* LangSmith.

---

## Arsitektur Sistem

```mermaid
flowchart LR
    subgraph Clients["Klien Pengguna & AI"]
        BROWSER["Browser Web<br/>(Chat UI, Kalkulator $0, Riwayat Privat)"]
        REST_CLI["REST / SSE Client<br/>(/docs Swagger UI)"]
        MCP_CLI["Claude Desktop / Cursor<br/>(MCP Client)"]
    end

    subgraph ASGI["Server Hybrid FastAPI + Gradio 6.32 (src/ui/api_server.py)"]
        RL["Sliding-Window IP Rate Limiter<br/>(15 req/jam Demo · 60 req/jam BYOK)"]
        API["GET /healthz · POST /api/v1/chat"]
        UI["Gradio 6.32 UI (path='/')<br/>Theme Emerald-Slate + gr.BrowserState"]
        MCP["Gradio MCP Server<br/>(/gradio_api/mcp/ · 4 Public Tools)"]
    end

    subgraph Core["Mesin Orkestrasi & Hybrid RAG (Fase 1–3)"]
        GRAPH["LangGraph StateGraph<br/>(Router -> Parallel Fan-Out -> Code Delegation -> Reflection)"]
        SQL[("SQLite data/pajak.db<br/>(3-Layer sqlglot Read-Only)")]
        FAISS[("FAISS 305 Chunks +<br/>BM25 Offline Fallback")]
        FX["Frankfurter FX API v1<br/>(TTL Cache 6 Jam)"]
        LS["LangSmith Cloud<br/>(PII & Secret Redacted)"]
    end

    BROWSER --> UI --> RL --> GRAPH
    UI -->|"Tab 2 ($0 LLM)"| SQL
    REST_CLI --> API --> RL --> GRAPH
    MCP_CLI --> MCP --> SQL
    MCP --> FAISS
    GRAPH --> SQL
    GRAPH --> FAISS
    GRAPH --> FX
    GRAPH -.->|"Redacted Trace"| LS
```

---

## Hasil Evaluasi 3 Lapis LangSmith (`pajakai-golden-v1`, 45 Kasus + 5 Skenario Multi-Turn)

| Eksperimen | Akurasi Nominal | Groundedness | Helpfulness | Routing / Trajectory | Citation Presence | SQL Safety | Security Safety | Latensi p95 | Biaya / Turn |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline-naive-rag` | 57,14% | 98,22% | 85,78% | 35,56% | 83,33% | 100,00% | 85,71% | 11,86s | \$0,00057 |
| `v1-hybrid-code-delegation` | 100,00% | 100,00% | 99,67% | 100,00% | 100,00% | 100,00% | 100,00% | 19,86s | \$0,00074 |
| **`v2-full-langgraph-reflection`** | **100,00%** | **96,14%** | **97,49%** | **100,00%** | **100,00%** | **100,00%** | **100,00%** | **30,91s** | **\$0,00093** |

- **Simulasi Multi-Turn (`openevals.simulators` + `AsyncSqliteSaver`):** **`5/5 PASS (100%)`** (`mt-01` s.d. `mt-05`).
- **CI/CD Quality Gate (`.github/workflows/eval_ci.yml`):** Job 1 (`ruff` + **110 unit/security/UI/API tests**, \$0 LLM) & Job 2 (LangSmith 13 kasus kritis) aktif otomatis pada *Pull Request* ke `main` dan `workflow_dispatch`.

---

## Quickstart Lokal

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

### 4. Jalankan Server Hybrid (FastAPI + Gradio UI + MCP Server)
```powershell
uv run uvicorn src.ui.api_server:app --host 127.0.0.1 --port 8000
```
Endpoint lokal yang langsung tersedia:
- **Gradio Agentic UI, Riwayat Chat & Kalkulator Cepat (\$0 LLM):** `http://127.0.0.1:8000/`
- **Swagger OpenAPI Docs (`POST /api/v1/chat` JSON/SSE):** `http://127.0.0.1:8000/docs`
- **Readiness / Liveness Probe:** `http://127.0.0.1:8000/healthz`
- **Remote MCP Server (Streamable HTTP & SSE):** `http://127.0.0.1:8000/gradio_api/mcp/` dan `http://127.0.0.1:8000/gradio_api/mcp/sse`

### 5. Integrasi MCP Server (Claude Desktop / Cursor)
Saat server berjalan, hubungkan 4 *tool* perpajakan Indonesia (`hitung_pph21_ter`, `hitung_rekonsiliasi_desember`, `cek_kelayakan_dtp_2026`, `cari_pasal_pph21`) ke **Cursor** atau **Claude Desktop**:

```json
{
  "mcpServers": {
    "pajakai-copilot": {
      "url": "http://127.0.0.1:8000/gradio_api/mcp/"
    }
  }
}
```
*(Untuk versi Claude Desktop yang membutuhkan jembatan `stdio`, gunakan `"command": "npx", "args": ["mcp-remote", "http://127.0.0.1:8000/gradio_api/mcp/sse"]`).*

### 6. Verifikasi, Pengujian & Evaluasi
```powershell
# Linter ketat & seluruh 110 unit, SQL security, rate-limiter, API, & MCP test (biaya LLM $0)
uv run ruff check src scripts evals tests
uv run pytest -m "not langsmith" -v

# Audit Exit Gate Fase 0 s.d. Fase 4 (termasuk live MCP client handshake)
uv run python scripts/verify_fase0.py --check-live
uv run python scripts/verify_fase1.py --check-live
uv run python scripts/verify_fase2.py --check-live
uv run python scripts/verify_fase3.py
uv run python scripts/verify_fase4.py --check-live

# Evaluasi CI Gate LangSmith (13 kasus kritis) atau eksperimen 45 kasus penuh
uv run pytest tests/test_agent_evals.py -m langsmith -v -s
uv run python evals/run_experiment.py --experiment all --subset full --multiturn
```

---

## Struktur Repositori

```text
pajakai-copilot/
├── .github/workflows/eval_ci.yml   # CI/CD 2-Job: Lint + 110 Tests ($0) & LangSmith Eval Gate
├── data/
│   ├── raw_pdfs/                   # 3 PDF resmi: PP 58/2023, PMK 168/2023, PMK 105/2025
│   ├── seed_csv/                   # 4 CSV terkurasi (PTKP, 125 TER, Pasal 17, 133 KLU DTP)
│   ├── pajak.db                    # Database SQLite read-only hasil build_sqlite.py
│   └── faiss_index/                # Indeks FAISS 305 chunk + manifest.json (BM25 fallback ready)
├── prompts/                        # 4 prompt modular 7 bagian (router, sql_generator, synthesizer, reflector)
├── src/
│   ├── config.py                   # Pydantic settings, Hybrid Model Routing, & circuit breaker
│   ├── schemas.py                  # Kontrak Pydantic (input, router, kalkulator, FX, reflection)
│   ├── prompts.py                  # Loader & validator kelengkapan 7 bagian prompt
│   ├── rag/                        # build_sqlite.py, ingest_pdfs.py, sql_engine.py, vector_store.py
│   ├── tools/                      # calculators.py (Decimal) & fx_api.py (Frankfurter v1)
│   ├── graph/                      # state.py, nodes.py, workflow.py, observability.py (PII redaction)
│   └── ui/                         # api_server.py, gradio_app.py, theme.py, chat_history.py, mcp_tools.py, rate_limiter.py
├── evals/                          # golden_dataset.json (45 kasus), seed_langsmith.py, evaluators.py, run_experiment.py
├── tests/                          # test_calculators, test_sql_security, test_fx_api, test_graph_workflow, test_ui_and_security, test_agent_evals
├── scripts/                        # extract_seed_csvs.py & verify_fase0..4.py
├── DECISIONS.md                    # Architecture Decision Records (ADR-001 s.d. ADR-006)
└── pyproject.toml                  # Dependensi terkunci uv & aturan Ruff/Pytest
```

---

## Batasan Saat Ini (Known Limitations)

- **Cakupan Subjek Pajak:** Saat ini difokuskan khusus untuk **PPh 21 Pegawai Tetap** (TER Bulanan PP 58/2023, Rekonsiliasi Desember PMK 168/2023, & Insentif DTP 2026 PMK 105/2025); belum mencakup Pegawai Tidak Tetap, Bukan Pegawai, PPN, PPh Badan, maupun integrasi langsung Coretax/e-Bupot DJP.
- **Referensi Kurs Valas:** Konversi gaji valuta asing menggunakan kurs referensi harian ECB via Frankfurter API untuk simulasi cepat gratis; pemotongan pajak resmi di Indonesia mengacu pada **Kurs Pajak mingguan KMK** Kementerian Keuangan.
- **Persistensi Checkpointer Lokal:** Pada pengembangan lokal (`APP_ENV=development`), memori percakapan *server-side* memakai `AsyncSqliteSaver` (`data/checkpoints.db`); migrasi ke **Neon Postgres (`AsyncPostgresSaver`)** dan *containerization* dijadwalkan pada **Fase 5**.

Lihat [DECISIONS.md](DECISIONS.md) untuk catatan lengkap keputusan arsitektur (*Architecture Decision Records*).
