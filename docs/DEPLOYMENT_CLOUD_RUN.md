# Panduan Deployment Produksi ke Google Cloud Run (`PajakAI Copilot`)

Dokumen ini memandu *deployment* **PajakAI Copilot** ke **Google Cloud Run** (**\$0/bulan Always-Free Tier**) terhubung ke **Neon Free Postgres** (*checkpointer* persisten lintas-*restart*) dan **LangSmith Cloud** (*tracing* dengan redaksi PII otomatis), lengkap dengan **4 lapis pertahanan *Anti-Denial-of-Wallet*** agar saldo/kredit GCP dan kuota LLM Anda terlindungi.

---

## Prasyarat Sebelum Deploy

1. **Migrasi Skema Neon Free Postgres (Satu Kali dari Lokal):**
   Pastikan `DATABASE_URL` (*pooled*) dan `DATABASE_DIRECT_URL` (*direct*) sudah terisi di `.env`, lalu jalankan:
   ```powershell
   uv run python scripts/migrate_postgres.py
   ```
   Pastikan muncul: `[PASS] Migrasi Neon Postgres berhasil! Tabel terverifikasi: ['checkpoint_blobs', 'checkpoint_migrations', 'checkpoint_writes', 'checkpoints']`.
2. **Pastikan Kode Terbaru Sudah di-Push ke GitHub `origin/main`** dan GitHub Actions **Job 1 + Job 2 hijau**.
3. **Pilih Region Tier 1 Always-Free (`asia-east1` Taiwan atau `us-central1`):**
   - Kuota gratis bulanan Google Cloud Run (**180.000 vCPU-detik**, **360.000 GiB-detik**, dan **2.000.000 permintaan/bulan**) dihitung pada **region Tier 1** (`asia-east1` Taiwan, `us-central1` Iowa, `us-east1`, `europe-west1`).
   - Region `asia-southeast1` (Singapura) termasuk **Tier 2** (lebih mahal ~15–30% dan tidak memanfaatkan kuota Tier 1 gratis secara optimal). Untuk portofolio publik berbiaya **\$0/bulan** yang tetap cepat dari Indonesia (~40–60 ms), gunakan **`asia-east1` (Taiwan)**.

---

## Opsi A (Termudah — Tanpa Install CLI): Deploy via Google Cloud Console & GitHub

1. Buka [Google Cloud Console $\to$ Cloud Run](https://console.cloud.google.com/run) $\to$ pastikan *Project* GCP khusus portofolio Anda aktif (aktifkan API **Cloud Run**, **Cloud Build**, dan **Artifact Registry** bila diminta).
2. Klik **Deploy container** $\to$ pilih **Service**.
3. Pilih **Continuously deploy from a repository (source or function)** $\to$ klik **Set up with Cloud Build**:
   - **Repository provider:** GitHub $\to$ pilih `DirzyAdam/pajakai-copilot`.
   - **Branch:** `^main$`
   - **Build Type:** **Dockerfile** (Source location: `/Dockerfile`).
4. **Konfigurasi Service & Scaling (Anti-Bill-Shock \$0/bulan):**
   - **Service name:** `pajakai-copilot`
   - **Region:** **`asia-east1` (Taiwan — Tier 1 Always-Free)** *(alternatif Tier 1: `us-central1`; alternatif latensi terendah berbayar Tier 2: `asia-southeast1`)*.
   - **Authentication:** **Allow public access** *(Allow unauthenticated invocations)*.
   - **Billing:** **Request-based** *(CPU hanya ditagih saat memproses request; scale to zero saat idle)*.
   - **Scaling:** Minimum instances = **`0`**, Maximum instances = **`1`** *(kunci keras `1` instance agar tidak pernah meledak secara horizontal saat diserang bot!)*.
   - **Ingress:** All.
5. Buka bagian **Containers, Networking, Security**:
   - **Container port:** `8000` *(Dockerfile patuh terhadap `$PORT` dinamis dari Cloud Run)*.
   - **Memory:** **`1 GiB`** | **CPU:** **`1`** | **Request timeout:** **`60`** detik | **Max concurrent requests:** **`20`**.
   - **Session affinity:** **Aktifkan (centang)** agar WebSocket/queue Gradio tetap melekat ke *instance* yang sama.
   - **Health checks $\to$ Startup probe:** HTTP `GET /healthz`, port `8000`.
   - **Variables & Secrets:** Tambahkan variabel berikut (sangat disarankan lewat **Secret Manager** untuk 4 kunci sensitif):
     - `APP_ENV=production`
     - `TRUST_PROXY_HEADERS=true`
     - `TRUST_PROXY_HOPS=1`
     - `RATE_LIMIT_PER_IP_PER_HOUR=15`
     - `GLOBAL_RATE_LIMIT_PER_HOUR=120`
     - `GLOBAL_RATE_LIMIT_PER_DAY=400`
     - `LANGSMITH_TRACING=true`
     - `LANGSMITH_PROJECT=pajakai-copilot-prod`
     - `GOOGLE_API_KEY` *(Secret)*
     - `GROQ_API_KEY` *(Secret)*
     - `LANGSMITH_API_KEY` *(Secret)*
     - `DATABASE_URL` *(Secret — gunakan URI **pooled** Neon!)*
6. Klik **Create** dan tunggu Cloud Build selesai membangun *image* (~3–5 menit) hingga muncul URL HTTPS publik `https://pajakai-copilot-xxxx-de.a.run.app`.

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
  --region asia-east1 `
  --allow-unauthenticated `
  --min-instances 0 `
  --max-instances 1 `
  --memory 1Gi `
  --cpu 1 `
  --concurrency 20 `
  --timeout 60 `
  --session-affinity `
  --set-env-vars "APP_ENV=production,TRUST_PROXY_HEADERS=true,TRUST_PROXY_HOPS=1,GLOBAL_RATE_LIMIT_PER_HOUR=120,GLOBAL_RATE_LIMIT_PER_DAY=400,LANGSMITH_TRACING=true,LANGSMITH_PROJECT=pajakai-copilot-prod" `
  --set-env-vars "GOOGLE_API_KEY=<ISI_KEY>,GROQ_API_KEY=<ISI_KEY>,LANGSMITH_API_KEY=<ISI_KEY>,DATABASE_URL=<ISI_NEON_POOLED_URI>"
```
*(Untuk keamanan ekstra, simpan 4 rahasia di GCP Secret Manager dan ganti baris terakhir dengan `--set-secrets="GOOGLE_API_KEY=google-api-key:latest,GROQ_API_KEY=groq-api-key:latest,LANGSMITH_API_KEY=langsmith-api-key:latest,DATABASE_URL=neon-database-url:latest"`.)*

---

## Arsitektur Anti-Tagihan-Bengkak (*Anti-Denial-of-Wallet*, 4 Lapis)

Karena **Google Cloud Billing Budget Alert bersifat pasif** (hanya mengirim email, tidak otomatis menghentikan layanan), gunakan keempat lapis berikut secara bersamaan:

### Lapis 1 — Pertahanan Aplikasi (Sudah Aktif di Kode)
- **Anti-Spoofing `X-Forwarded-For` (`TRUST_PROXY_HOPS=1`):** IP diambil dari sisi kanan yang ditempelkan Google Edge, sehingga header palsu `X-Forwarded-For: 1.2.3.x` mustahil mem-bypass *rate limiter*.
- **Kuota Per-IP + Kuota Global Demo:** Maks `15 req/jam/IP` serta batas keras global lintas semua pengunjung **`120 req/jam`** dan **`400 req/hari`** untuk kunci demo server (pengguna BYOK tetap bisa memakai kuncinya sendiri tanpa menyentuh kuota server).
- **Isolasi Keras BYOK:** Kunci BYOK palsu ditolak, dan sesi BYOK tidak pernah diam-diam *fallback* ke kunci Groq/Gemini milik server.
- **Anti-Flood HTTP/MCP & Max Body Size:** Middleware ASGI menolak payload `> 64 KB` pada API/MCP (`413`), membatasi *burst* MCP (`60/menit/IP`) & HTTP umum (`180/menit/IP`), meng-cache probe `/healthz` selama 10 detik (melindungi kuota 100 CU-jam Neon Free), serta membatasi seluruh *cache* RAM agar bebas OOM.

### Lapis 2 — Batas Keras Infrastruktur Cloud Run (`--max-instances=1`)
- Dengan **`--max-instances=1`**, `1 vCPU`, `1 GiB RAM`, dan *request-based billing* pada region Tier 1 (`asia-east1`), Cloud Run **mustahil** melakukan *scale-out* ke puluhan kontainer saat terjadi lonjakan trafik atau serangan bot.
- Bahkan pada skenario ekstrem 1 kontainer jenuh 100% terus-menerus selama **24 jam penuh**, pemakaiannya (`86.400 vCPU-detik`) masih **di bawah separuh** kuota gratis bulanan `180.000 vCPU-detik`!

### Lapis 3 — Hard \$0 Ceiling pada Seluruh Penyedia Eksternal
- **Google AI Studio:** Pastikan API key `GOOGLE_API_KEY` berasal dari proyek **Free Tier tanpa akun billing tertaut** (otomatis kembali `429` saat kuota habis, bukan menagih kartu kredit).
- **Groq:** Gunakan akun **Developer Free Tier** tanpa kartu kredit tertaut.
- **Neon Free Postgres:** Paket Free otomatis *pause* jika mencapai 100 CU-jam atau 0,5 GB (tidak pernah menagih otomatis). Selain itu tombol **Hapus Sesi / Bersihkan** di UI langsung memanggil `adelete_thread()` untuk menjaga storage tetap lega.
- **LangSmith Developer Free:** Setel *Usage Limit* di dasbor LangSmith ke batas gratis (`5.000` trace/bulan).

### Lapis 4 — GCP Budget Alert (\$1/bulan) + Opsional Automated Billing Kill-Switch
1. **Pasang Budget Alert Wajib (\$1/bulan):**
   - Buka [Google Cloud Console $\to$ Billing $\to$ Budgets & alerts](https://console.cloud.google.com/billing/budgets) $\to$ **Create Budget** $\to$ `pajakai-copilot-free-guard` $\to$ *Target amount* **\$1** dengan ambang **50%, 90%, 100%**.
2. **Automated Kill-Switch (Sangat Disarankan untuk Demo Publik 24/7):**
   - Gunakan **Project GCP terpisah khusus demo** agar tidak mengganggu layanan lain.
   - Centang **Connect a Pub/Sub topic to this budget** pada layar Budget Alert di atas (mis. topik `billing-alerts`).
   - Buat 1 **Cloud Run Function** ringan (Gen 2, pemicu Pub/Sub `billing-alerts`) dengan izin IAM `Billing Project Manager` yang memanggil `cloudbilling.projects.updateBillingInfo(name="projects/<PROJECT_ID>", body={"billingAccountName": ""})` ketika `costAmount >= budgetAmount` (pola resmi Google Cloud: [Cap/Disable Billing with Notifications](https://cloud.google.com/billing/docs/how-to/notify#cap_disable_billing_to_stop_usage)).
   - *(Opsional Edge WAF)*: Bila Anda memiliki domain pribadi, arahkan domain ke Cloud Run melalui **Cloudflare Free Proxy** untuk perlindungan DDoS L7 & *Bot Fight Mode* gratis sebelum trafik menyentuh Cloud Run.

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
