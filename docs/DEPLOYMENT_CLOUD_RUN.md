# Panduan Deployment Produksi ke Google Cloud Run (`PajakAI Copilot`)

Dokumen ini memandu *deployment* **PajakAI Copilot** ke **Google Cloud Run** (*bootstrap* **\$0/bulan Always-Free**) terhubung ke **Neon Free Postgres** (*checkpointer* persisten lintas-*restart*) dan **LangSmith Cloud** (*tracing* dengan redaksi PII otomatis).

---

## Prasyarat Sebelum Deploy

1. **Migrasi Skema Neon Free Postgres (Satu Kali dari Lokal):**
   Pastikan `DATABASE_URL` (*pooled*) dan `DATABASE_DIRECT_URL` (*direct*) sudah terisi di `.env`, lalu jalankan:
   ```powershell
   uv run python scripts/migrate_postgres.py
   ```
   Pastikan muncul: `[PASS] Migrasi Neon Postgres berhasil! Tabel terverifikasi: ['checkpoint_blobs', 'checkpoint_migrations', 'checkpoint_writes', 'checkpoints']`.
2. **Pastikan Kode Terbaru Sudah di-Push ke GitHub `origin/main`** dan GitHub Actions **Job 1 + Job 2 hijau**.
3. **Pasang GCP Billing Budget Alert (\$1/bulan) — Wajib untuk Ketenangan:**
   - Buka [Google Cloud Console $\to$ Billing $\to$ Budgets & alerts](https://console.cloud.google.com/billing/budgets).
   - Klik **Create Budget** $\to$ beri nama `pajakai-copilot-free-guard` $\to$ setel *Target amount* **\$1** dengan notifikasi email pada **50%, 90%, dan 100%**.

---

## Opsi A (Termudah — Tanpa Install CLI): Deploy via Google Cloud Console & GitHub

1. Buka [Google Cloud Console $\to$ Cloud Run](https://console.cloud.google.com/run) $\to$ pastikan *Project* GCP Anda aktif (aktifkan API **Cloud Run**, **Cloud Build**, dan **Artifact Registry** bila diminta).
2. Klik **Deploy container** $\to$ pilih **Service**.
3. Pilih **Continuously deploy from a repository (source or function)** $\to$ klik **Set up with Cloud Build**:
   - **Repository provider:** GitHub $\to$ pilih `DirzyAdam/pajakai-copilot`.
   - **Branch:** `^main$`
   - **Build Type:** **Dockerfile** (Source location: `/Dockerfile`).
4. **Konfigurasi Service & Scaling (Hemat \$0/bulan):**
   - **Service name:** `pajakai-copilot`
   - **Region:** **`asia-southeast1` (Singapura)** *(terdekat dengan Neon `ap-southeast-1` Singapura & cepat dari Indonesia)* — alternatif: `asia-southeast2` (Jakarta) atau `us-central1`.
   - **Authentication:** **Allow public access** *(atau Allow unauthenticated invocations)*.
   - **Billing:** Request-based *(scale to zero saat tidak ada trafik)*.
   - **Scaling:** Minimum instances = **`0`**, Maximum instances = **`2`**.
   - **Ingress:** All.
5. Buka bagian **Containers, Networking, Security**:
   - **Container port:** `8000` *(Dockerfile juga patuh terhadap `$PORT` otomatis dari Cloud Run)*.
   - **Memory:** **`1 GiB`** | **CPU:** **`1`** | **Request timeout:** `300` detik | **Max concurrent requests:** `40`.
   - **Session affinity:** **Aktifkan (centang)** agar WebSocket/queue Gradio tetap melekat ke *instance* yang sama.
   - **Health checks $\to$ Startup probe:** HTTP `GET /healthz`, port `8000`.
   - **Variables & Secrets:** Tambahkan *environment variables* berikut (disarankan via **Secret Manager** untuk 4 kunci sensitif):
     - `APP_ENV=production`
     - `TRUST_PROXY_HEADERS=true`
     - `LANGSMITH_TRACING=true`
     - `LANGSMITH_PROJECT=pajakai-copilot-prod`
     - `GOOGLE_API_KEY` *(Secret)*
     - `GROQ_API_KEY` *(Secret)*
     - `LANGSMITH_API_KEY` *(Secret)*
     - `DATABASE_URL` *(Secret — gunakan URI **pooled** Neon!)*
6. Klik **Create** dan tunggu Cloud Build selesai membangun *image* (~3–5 menit) hingga muncul URL HTTPS publik `https://pajakai-copilot-xxxx-as.a.run.app`.

---

## Opsi B (Via `gcloud` CLI — 1 Perintah)

Jika Anda menginstal [Google Cloud CLI (`gcloud`)](https://cloud.google.com/sdk/docs/install):

```powershell
# 1. Login & pilih project GCP
gcloud auth login
gcloud config set project <PROJECT_ID_ANDA>
gcloud services enable run.googleapis.com cloudbuild.googleapis.com artifactregistry.googleapis.com

# 2. Deploy langsung dari source (Cloud Build menggunakan Dockerfile otomatis)
gcloud run deploy pajakai-copilot `
  --source . `
  --region asia-southeast1 `
  --allow-unauthenticated `
  --min-instances 0 `
  --max-instances 2 `
  --memory 1Gi `
  --cpu 1 `
  --concurrency 40 `
  --timeout 300 `
  --session-affinity `
  --set-env-vars "APP_ENV=production,TRUST_PROXY_HEADERS=true,LANGSMITH_TRACING=true,LANGSMITH_PROJECT=pajakai-copilot-prod" `
  --set-env-vars "GOOGLE_API_KEY=<ISI_KEY>,GROQ_API_KEY=<ISI_KEY>,LANGSMITH_API_KEY=<ISI_KEY>,DATABASE_URL=<ISI_NEON_POOLED_URI>"
```
*(Untuk keamanan ekstra pada produksi jangka panjang, simpan 4 rahasia di GCP Secret Manager dan ganti baris terakhir dengan `--set-secrets="GOOGLE_API_KEY=google-api-key:latest,GROQ_API_KEY=groq-api-key:latest,LANGSMITH_API_KEY=langsmith-api-key:latest,DATABASE_URL=neon-database-url:latest"`.)*

---

## Verifikasi Pasca-Deployment

Setelah URL publik Cloud Run aktif, jalankan *smoke test* produksi penuh dari terminal lokal Anda:

```powershell
# 1. Uji /healthz (postgres=ok), /docs, /, MCP 4 tools, dan multi-turn + redaksi NIK
uv run python scripts/smoke_test_deployment.py `
  --base-url https://<URL_CLOUD_RUN_ANDA> `
  --expect-postgres `
  --mode full

# 2. (Opsional) Uji pemblokiran rate limiter HTTP 429 pada hit ke-16
uv run python scripts/smoke_test_deployment.py `
  --base-url https://<URL_CLOUD_RUN_ANDA> `
  --expect-postgres `
  --mode health `
  --test-rate-limit
```

Terakhir, buka dasbor **LangSmith $\to$ Project `pajakai-copilot-prod`** dan pastikan:
1. Setiap giliran tercatat sebagai 1 *trace* lengkap.
2. Nomor NIK sintetis `3201012345670001` pada uji di atas otomatis teredaksi menjadi **`[REDACTED_NIK]`**.
