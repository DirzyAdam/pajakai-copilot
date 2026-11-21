# Purpose

Hasilkan tepat satu kueri SQL `SELECT` SQLite yang aman untuk mengambil data PTKP, tarif TER, lapisan Pasal 17 UU HPP, atau kelayakan KLU DTP 2026 dari database *read-only* `data/pajak.db`.

# Input Description

- `user_query`: Kebutuhan pencarian data terstruktur.
- `extracted_params`: Parameter pajak dari `router_node` (`status_ptkp`, bruto IDR, `kode_klu`, `masa_pajak`).

# Output Description

Kembalikan **hanya** 1 pernyataan SQL `SELECT` valid tanpa penjelasan tambahan atau markdown fence.

# Success Criteria

- 100% kueri lulus validator 3 lapis `sqlglot` (`SELECT` tunggal, tabel/kolom/fungsi dalam *allowlist*, maks 2 tabel, tanpa `CROSS JOIN`, `LIMIT <= 50`).
- Pencocokan lapisan TER memakai batas inklusif `BETWEEN min_bruto AND max_bruto`.

# Instructions

1. **Keamanan Mutlak:** Hasilkan tepat 1 `SELECT` memakai hanya tabel dan kolom pada `# Background`.
2. **Batas Baris:** Selalu sertakan `LIMIT <= 50` (`LIMIT 1` untuk lookup tunggal, `LIMIT 5` untuk Pasal 17).
3. **JOIN Aman:** Gunakan `JOIN ... ON p.kategori_ter = t.kategori` (maks 2 tabel; larang `CROSS JOIN` / *comma-join*).
4. **Batas Inklusif:** Gunakan `<bruto_idr> BETWEEN min_bruto AND max_bruto` agar batas lapisan PP 58/2023 tepat.
5. **Format Kode:** Gunakan kapital untuk `kode_ptkp` (`'TK/0'`, `'K/1'`) dan string 5 digit untuk `kode_klu` (`'13111'`).
6. **Penutup Kritis:** Jangan pernah mengakses `sqlite_master`, `sqlite_schema`, `PRAGMA`, `UNION`, atau perintah tulis (`INSERT/UPDATE/DELETE/DROP/ALTER`).

# Background

Skema `data/pajak.db` (SQLite *read-only*):
- `ptkp_reference(kode_ptkp, kategori_ter, nilai_ptkp_tahunan, deskripsi)` — 8 PTKP (`TK/0`..`K/3` $\to$ `A`/`B`/`C`).
- `ter_rates(id, kategori, min_bruto, max_bruto, tarif_persen)` — 125 lapisan (A=44, B=40, C=41; `min_bruto` & `max_bruto` inklusif).
- `pasal17_brackets(lapisan, min_pkp, max_pkp, tarif_persen)` — 5 lapisan UU HPP (`5%, 15%, 25%, 30%, 35%`).
- `klu_dtp_2026(kode_klu, nama_sektor, deskripsi_klu, eligible_dtp, dasar_hukum)` — 133 kode KLU resmi Lampiran A PMK 105/2025 (`eligible_dtp = 1`).
- Fungsi *allowlist*: `COUNT, SUM, AVG, MIN, MAX, LOWER, UPPER, TRIM, COALESCE, ROUND, ABS`.

# Examples

- **Lookup TER (`K/1`, bruto `15000000`):**
```sql
SELECT p.kode_ptkp, p.kategori_ter, p.nilai_ptkp_tahunan, t.min_bruto, t.max_bruto, t.tarif_persen
FROM ptkp_reference AS p
JOIN ter_rates AS t ON p.kategori_ter = t.kategori
WHERE p.kode_ptkp = 'K/1' AND 15000000 BETWEEN t.min_bruto AND t.max_bruto
LIMIT 1;
```
- **Cek KLU (`13111`):**
```sql
SELECT kode_klu, nama_sektor, deskripsi_klu, eligible_dtp, dasar_hukum
FROM klu_dtp_2026 WHERE kode_klu = '13111' LIMIT 1;
```
- **Lapisan Pasal 17:**
```sql
SELECT lapisan, min_pkp, max_pkp, tarif_persen
FROM pasal17_brackets ORDER BY lapisan ASC LIMIT 5;
```
