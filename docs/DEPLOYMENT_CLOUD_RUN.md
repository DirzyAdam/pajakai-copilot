# Panduan Deployment Produksi ke Google Cloud Run (`PajakAI Copilot`)

Dokumen ini memandu *deployment* **PajakAI Copilot** ke **Google Cloud Run** (**\$0/bulan Always-Free Tier**) terhubung ke **Neon Free Postgres** (*checkpointer* persisten lintas-*restart*) dan **LangSmith Cloud** (*tracing* dengan redaksi PII otomatis), lengkap dengan **4 lapis pertahanan *Anti-Denial-of-Wallet*** dan *service account* berprinsip *Least Privilege*.

- **URL Produksi Live:** `https://pajakai-copilot-708194695936.asia-east1.run.app`
- **Swagger OpenAPI:** `https://pajakai-copilot-708194695936.asia-east1.run.app/docs`
- **Readiness Probe:** `https://pajakai-copilot-708194695936.asia-east1.run.app/health` *(alias lokal/internal: `/healthz`)*
- **Remote MCP Server:** `https://pajakai-copilot-708194695936.asia-east1.run.app/gradio_api/mcp/`

---

## Prasyarat Sebelum Deploy

1. **Migrasi Skema & Seeding Unified Neon Free Postgres (Satu Kali dari Lokal):**
   Pastikan `DATABASE_URL` (*pooled*) dan `DATABASE_DIRECT_URL` (*direct*) sudah terisi di `.env`, lalu jalankan:
   ```powershell
   uv run python scripts/migrate_postgres.py
   ```
   Pastikan muncul: `[PASS] Migrasi Neon Postgres berhasil! pgvector=v..., tabel terverifikasi: ['checkpoint_blobs', 'checkpoint_migrations', 'checkpoint_writes', 'checkpoints', 'legal_chunks']`.
   *(Untuk mengisi ulang atau memperbarui pasal regulasi PDF baru ke tabel `legal_chunks` Neon `pgvector` tanpa rebuild Docker, jalankan `uv run python -m src.rag.ingest_pdfs --push-pgvector`.)*
2. **Pastikan Kode Terbaru Sudah di-Push ke GitHub `origin/main`** dan GitHub Actions **Job 1 + Job 2 hijau**.
3. **Buat *Dedicated Service Account* Berprinsip *Least Privilege* (`pajakai-copilot-runner`):**
   *(Menghindari penggunaan default Compute Engine SA yang haknya terlalu luas sekaligus mencegah galat `iam.serviceAccounts.actAs` saat submit form Cloud Run.)*
   - Buka [Google Cloud Console $\to$ IAM & Admin $\to$ Service Accounts](https://console.cloud.google.com/iam-admin/serviceaccounts) $\to$ klik **+ Create service account**.
   - **Service account name:** `pajakai-copilot-runner` $\to$ **Create and continue**.
   - **Permissions (Optional):**
     - Jika menyimpan 4 kunci di **Secret Manager** $\to$ tambahkan 1 peran saja: **`Secret Manager Secret Accessor`**.
     - Jika menaruh 4 kunci di *Environment variables* biasa $\to$ **biarkan kosong** (*zero-privilege*).
   - **Principals with access:**
     - **Service account users role:** isi **alamat email Google Anda** *(memberikan izin `iam.serviceAccounts.actAs`)*.
     - **Service account admins role:** biarkan kosong $\to$ klik **Done**.
4. **Pilih Region Tier 1 Always-Free (`asia-east1` Taiwan atau `us-central1`):**
   - Kuota gratis bulanan Google Cloud Run (**180.000 vCPU-detik**, **360.000 GiB-detik**, dan **2.000.000 permintaan/bulan**) berlaku pada **region Tier 1** (`asia-east1` Taiwan, `us-central1` Iowa, `us-east1`, `europe-west1`).
   - Region `asia-southeast1` (Singapura) termasuk **Tier 2** (tidak memanfaatkan kuota gratis Tier 1 secara optimal). Gunakan **`asia-east1` (Taiwan)** untuk biaya **\$0/bulan** yang tetap responsif dari Indonesia (~40–60 ms).

---

## Opsi A (Termudah — Tanpa Install CLI): Deploy via Google Cloud Console & GitHub

1. Buka [Google Cloud Console $\to$ Cloud Run](https://console.cloud.google.com/run) $\to$ pastikan *Project* GCP khusus portofolio Anda aktif (aktifkan API **Cloud Run**, **Cloud Build**, dan **Artifact Registry** bila diminta).
2. Klik **Deploy container** $\to$ pilih **Service**.
3. Pilih **Continuously deploy from a repository (source or function)** $\to$ klik **Set up with Cloud Build**:
   - **Repository provider:** GitHub $\to$ pilih `DirzyAdam/pajakai-copilot`.
   - **Branch:** `^main$`
   - **Build Type:** **Dockerfile** (Source location: `/Dockerfile`).
4. **Konfigurasi Dasar Service:**
   - **Service name:** `pajakai-copilot`
   - **Region:** **`asia-east1` (Taiwan — Tier 1 Always-Free)**
   - **Custom URL:** **Biarkan kosong** *(otomatis mendapat URL HTTPS gratis `*.run.app` ber-SSL resmi)*.
   - **Authentication:** **Allow public access** *(Allow unauthenticated invocations)*.
   - **Billing:** **Request-based** *(CPU hanya ditagih saat memproses request; scale to zero saat idle)*.
   - **Service scaling / Revision scaling:** Minimum instances = **`0`**, Maximum instances = **`1`** *(batas keras anti-Denial-of-Wallet)*.
   - **Ingress:** All.
5. Buka bagian **Container(s), Volumes, Networking, Security**:
   - **Container(s) — Settings:**
     - **Container port:** `8000` *(Dockerfile patuh terhadap `$PORT` dinamis Cloud Run)*.
     - **Memory:** **`1 GiB`** | **CPU:** **`1`**
     - **Ephemeral disk:** **Jangan dicentang** *(aplikasi berjalan stateless & read-only)*.
     - **Request timeout:** **`60`** detik | **Maximum concurrent requests per instance:** **`20`**.
     - **Execution environment:** **`Default`** *(Second generation — jaringan & startup lebih cepat; image produksi sudah strict zero-FAISS / zero-pickle tanpa `libgomp1`)*.
     - **Add container:** **Tidak perlu** *(aplikasi sudah single-container hybrid)*.
   - **Container(s) — Variables & Secrets:**
     - Tambahkan **9 Environment variables** (klik **Add variable**):
       | Name | Value |
       | :--- | :--- |
       | `APP_ENV` | `production` |
       | `VECTOR_STORE_BACKEND` | `auto` |
       | `TRUST_PROXY_HEADERS` | `true` |
       | `TRUST_PROXY_HOPS` | `1` |
       | `RATE_LIMIT_PER_IP_PER_HOUR` | `15` |
       | `GLOBAL_RATE_LIMIT_PER_HOUR` | `120` |
       | `GLOBAL_RATE_LIMIT_PER_DAY` | `400` |
       | `LANGSMITH_TRACING` | `true` |
       | `LANGSMITH_PROJECT` | `pajakai-copilot-prod` |
       *(Opsional: tambahkan `BROWSER_STATE_SECRET` bila ingin mengganti kunci enkripsi bawaan riwayat chat `localStorage`.)*
     - Tambahkan **4 Kunci Rahasia** via **Reference a secret (Secret Manager)** *(gratis hingga 6 versi aktif/bulan di GCP Free Tier, tipe **Exposed as environment variable**)* atau langsung sebagai *Environment variables*:
       - `GOOGLE_API_KEY` *(dari Google AI Studio Free Tier tanpa billing)*
       - `GROQ_API_KEY` *(dari Groq Developer Free Tier)*
       - `LANGSMITH_API_KEY` *(dari LangSmith)*
       - `DATABASE_URL` *(URI **pooled** Neon mengandung `-pooler`, bukan `DATABASE_DIRECT_URL`, tanpa tanda kutip)*
   - **Container(s) — Health checks (Add health check $\to$ Startup probe HTTP):**
     - **Path:** **`/health`** | **Port:** **`8000`**
     - **Initial delay:** `10` detik | **Period:** `10` detik | **Timeout:** `5` detik | **Failure threshold:** `6`
     - *(Gunakan `/health` agar konsisten antara probe internal dan akses publik; Google Frontend Cloud Run mereservasi `/healthz` pada trafik eksternal `*.run.app` sehingga mengembalikan 404 sebelum mencapai kontainer, sementara `/healthz` tetap tersedia sebagai alias internal/lokal. Cukup aktifkan **Startup probe** saja tanpa Liveness probe berkala agar Neon Free Postgres hemat compute hours saat idle.)*
   - **Container(s) — Cloud SQL connections:** **Biarkan kosong** *(kita memakai Neon Free Postgres lewat TLS, bukan Cloud SQL)*.
   - **Networking:**
     - ✅ **Centang HANYA `Session affinity`** *(menjaga streaming/queue Gradio tetap konsisten)*.
     - ❌ **Jangan centang** `Use HTTP/2 end-to-end`, `Connect to a VPC for outbound traffic`, maupun `Join a Service Mesh`.
   - **Security:**
     - **Service account:** pilih **`pajakai-copilot-runner@...iam.gserviceaccount.com`**.
     - **Binary Authorization:** **Jangan dicentang**.
     - **Encryption:** pilih **`Google-managed encryption key`** *(gratis \$0; jangan pilih Cloud KMS key)*.
6. Klik **Create** dan tunggu Cloud Build selesai membangun *image* (~3–5 menit) hingga layanan berstatus hijau dan URL HTTPS publik aktif.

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
  --service-account pajakai-copilot-runner@<PROJECT_ID_ANDA>.iam.gserviceaccount.com `
  --allow-unauthenticated `
  --min-instances 0 `
  --max-instances 1 `
  --memory 1Gi `
  --cpu 1 `
  --concurrency 20 `
  --timeout 60 `
  --session-affinity `
  --set-env-vars "APP_ENV=production,VECTOR_STORE_BACKEND=auto,TRUST_PROXY_HEADERS=true,TRUST_PROXY_HOPS=1,RATE_LIMIT_PER_IP_PER_HOUR=15,GLOBAL_RATE_LIMIT_PER_HOUR=120,GLOBAL_RATE_LIMIT_PER_DAY=400,LANGSMITH_TRACING=true,LANGSMITH_PROJECT=pajakai-copilot-prod" `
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
- **Anti-Flood HTTP/MCP & Max Body Size:** Middleware ASGI menolak payload `> 64 KB` pada API/MCP (`413`), membatasi *burst* MCP (`60/menit/IP`) & HTTP umum (`180/menit/IP`), meng-cache probe `/health` selama 10 detik, menggunakan `min_size=0` pool + **TTL Result Cache 5 menit** pada `pgvector` (melindungi kuota 100 CU-jam Neon Free), serta membatasi seluruh *cache* RAM agar bebas OOM.

### Lapis 2 — Batas Keras Infrastruktur Cloud Run (`--max-instances=1`)
- Dengan **`--max-instances=1`**, `1 vCPU`, `1 GiB RAM`, dan *request-based billing* pada region Tier 1 (`asia-east1`), Cloud Run **mustahil** melakukan *scale-out* ke puluhan kontainer saat terjadi lonjakan trafik atau serangan bot.
- Bahkan pada skenario ekstrem 1 kontainer jenuh 100% terus-menerus selama **24 jam penuh**, pemakaiannya (`86.400 vCPU-detik`) masih **di bawah separuh** kuota gratis bulanan `180.000 vCPU-detik`.

### Lapis 3 — Hard \$0 Ceiling pada Seluruh Penyedia Eksternal
- **Google AI Studio:** Pastikan API key `GOOGLE_API_KEY` berasal dari proyek **Free Tier tanpa akun billing tertaut** (otomatis kembali `429` saat kuota habis, bukan menagih kartu kredit).
- **Groq:** Gunakan akun **Developer Free Tier** tanpa kartu kredit tertaut.
- **Neon Free Postgres:** Paket Free otomatis *pause* jika mencapai 100 CU-jam atau 0,5 GB (tidak pernah menagih otomatis). Tombol **Hapus Sesi / Bersihkan** di UI langsung memanggil `adelete_thread()` untuk menjaga storage tetap lega.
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
# 1. Uji /health (postgres=ok), /docs, /, MCP 4 tools, dan multi-turn + redaksi NIK
uv run python scripts/smoke_test_deployment.py `
  --base-url https://pajakai-copilot-708194695936.asia-east1.run.app `
  --expect-postgres `
  --mode full

# 2. (Opsional) Uji pemblokiran rate limiter HTTP 429 pada hit ke-16
uv run python scripts/smoke_test_deployment.py `
  --base-url https://pajakai-copilot-708194695936.asia-east1.run.app `
  --expect-postgres `
  --mode health `
  --test-rate-limit
```

Terakhir, buka dasbor **LangSmith $\to$ Project `pajakai-copilot-prod`** dan pastikan:
1. Setiap giliran tercatat sebagai 1 *trace* lengkap.
2. Nomor NIK sintetis `3201012345670001` pada uji di atas otomatis teredaksi menjadi **`[REDACTED_NIK]`**.
