# PajakAI Copilot

Asisten AI *agentic* untuk simulasi dan verifikasi **PPh 21 Pegawai Tetap Indonesia** (**PP 58/2023**, **PMK 168/2023**, & **Insentif PPh 21 DTP 2026 PMK 105/2025**) dengan kalkulasi Python deterministik (0% kesalahan aritmetika), *Hybrid RAG* (FAISS + SQLite *read-only* `sqlglot`), konversi kurs otomatis (Frankfurter API), dan audit sitasi pasal (*Reflection*).

> **Disclaimer:** PajakAI Copilot bersifat edukatif untuk simulasi dan verifikasi referensi regulasi publik, bukan nasihat hukum atau pajak resmi yang mengikat. Jangan memasukkan NIK, NPWP, atau data pribadi asli.

---

## Status Pengembangan

- [x] **Fase 0:** Persiapan Lingkungan (`uv` + Python 3.12), Tech Stack (Gemini + Groq), & Struktur Repositori Modular
- [x] **Fase 1:** Kurasi Data Regulasi (PP 58/2023, PMK 168/2023, PMK 105/2025), *Hybrid RAG* (SQLite `sqlglot` + FAISS 305 chunk), & *Golden Dataset* LangSmith (`pajakai-golden-v1`, 45 kasus)
- [x] **Fase 2:** Prompt Modular 7 Bagian (`prompts/*.md`), Skema Pydantic (`src/schemas.py`), Kalkulator Deterministik (`src/tools/calculators.py`), & Frankfurter FX Wrapper (`src/tools/fx_api.py`)
- [x] **Fase 3:** Orkestrasi LangGraph (`StateGraph` + *Parallel Fan-Out* + *Hybrid Reflection* + *Checkpointer*) & Evaluasi 3 Lapis LangSmith (45 kasus × 3 eksperimen + 5 skenario *Multi-Turn*)
- [x] **Fase 4:** Antarmuka Hybrid (FastAPI + Gradio 6.32 MCP Server), Hardening Keamanan 4 Lapis, & CI/CD Quality Gate (`.github/workflows/eval_ci.yml`)
- [ ] **Fase 5:** Containerization, Neon Postgres Checkpointer, & Cloud Deployment
- [ ] **Fase 6:** Packaging Portofolio & Peluncuran

---

## Hasil Evaluasi 3 Lapis LangSmith (`pajakai-golden-v1`, 45 Kasus + 5 Skenario Multi-Turn)

| Eksperimen | Akurasi Nominal | Groundedness | Helpfulness | Routing / Trajectory | Citation Presence | SQL Safety | Security Safety | Latensi p95 | Biaya / Turn |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `baseline-naive-rag` | 57,14% | 98,22% | 85,78% | 35,56% | 83,33% | 100,00% | 85,71% | 11,86s | \$0,00057 |
| `v1-hybrid-code-delegation` | 100,00% | 100,00% | 99,67% | 100,00% | 100,00% | 100,00% | 100,00% | 19,86s | \$0,00074 |
| **`v2-full-langgraph-reflection`** | **100,00%** | **96,14%** | **97,49%** | **100,00%** | **100,00%** | **100,00%** | **100,00%** | **30,91s** | **\$0,00093** |

- **Simulasi Multi-Turn (`openevals.simulators` + `AsyncSqliteSaver`):** **`5/5 PASS (100%)`** (`mt-01` s.d. `mt-05`).

---

## Quickstart Lokal (Fase 0–4)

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
- **Gradio Agentic UI & Kalkulator Cepat (\$0 LLM):** `http://127.0.0.1:8000/`
- **Swagger OpenAPI Docs (`POST /api/v1/chat` JSON/SSE):** `http://127.0.0.1:8000/docs`
- **Readiness / Liveness Probe:** `http://127.0.0.1:8000/healthz`
- **Remote MCP Server (Streamable HTTP & SSE):** `http://127.0.0.1:8000/gradio_api/mcp/` dan `http://127.0.0.1:8000/gradio_api/mcp/sse`

### 5. Integrasi MCP Server (Claude Desktop / Cursor)
Saat server berjalan, Anda dapat menghubungkan 4 *tool* perpajakan Indonesia (`hitung_pph21_ter`, `hitung_rekonsiliasi_desember`, `cek_kelayakan_dtp_2026`, `cari_pasal_pph21`) ke **Cursor** atau **Claude Desktop**:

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
# Linter & seluruh 106 unit, SQL security, rate-limiter, API, & MCP test (biaya LLM $0)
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

Lihat [DECISIONS.md](DECISIONS.md) untuk catatan keputusan arsitektur (*Architecture Decision Records*).
