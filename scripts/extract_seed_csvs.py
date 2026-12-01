"""Ekstraksi & kurasi 5 berkas CSV resmi PajakAI Copilot dari PDF regulasi di data/raw_pdfs/."""

from __future__ import annotations

import csv
import re
from pathlib import Path

import pymupdf

PROJECT_ROOT = Path(__file__).resolve().parent.parent
RAW_PDF_DIR = PROJECT_ROOT / "data" / "raw_pdfs"
SEED_CSV_DIR = PROJECT_ROOT / "data" / "seed_csv"

OPEN_UPPER_BOUND = 999_999_999_999

# ==============================================================================
# 1. Referensi PTKP & Pengelompokan Kategori TER (PP 58/2023 Pasal 2 & PMK 168/2023)
# ==============================================================================
PTKP_ROWS = [
    ("TK/0", "A", 54_000_000, "Tidak Kawin tanpa tanggungan"),
    ("TK/1", "A", 58_500_000, "Tidak Kawin dengan 1 tanggungan"),
    ("K/0", "A", 58_500_000, "Kawin tanpa tanggungan"),
    ("TK/2", "B", 63_000_000, "Tidak Kawin dengan 2 tanggungan"),
    ("TK/3", "B", 67_500_000, "Tidak Kawin dengan 3 tanggungan"),
    ("K/1", "B", 63_000_000, "Kawin dengan 1 tanggungan"),
    ("K/2", "B", 67_500_000, "Kawin dengan 2 tanggungan"),
    ("K/3", "C", 72_000_000, "Kawin dengan 3 tanggungan"),
]

# ==============================================================================
# 2. Lapisan Tarif Progresif Pasal 17 ayat (1) huruf a UU HPP (UU No. 7/2021)
# ==============================================================================
PASAL17_ROWS = [
    (1, 0, 60_000_000, 5.0),
    (2, 60_000_001, 250_000_000, 15.0),
    (3, 250_000_001, 500_000_000, 25.0),
    (4, 500_000_001, 5_000_000_000, 30.0),
    (5, 5_000_000_001, OPEN_UPPER_BOUND, 35.0),
]

# ==============================================================================
# 2b. Tarif Efektif Harian (TER Harian) Resmi Lampiran huruf D PP 58/2023 (hlm. 25)
#     Berlaku untuk Pegawai Tidak Tetap tidak dibayar bulanan (bruto harian <= Rp 2,5 jt)
# ==============================================================================
TER_DAILY_ROWS = [
    (1, 0, 450_000, 0.0, "PP 58/2023 Lampiran huruf D"),
    (2, 450_001, 2_500_000, 0.5, "PP 58/2023 Lampiran huruf D"),
]

# ==============================================================================
# 3. Tarif Efektif Bulanan (TER) Resmi Lampiran PP 58/2023 (A=44, B=40, C=41)
#    Diverifikasi baris per baris terhadap angka & teks terbilang hlm 11-24 PDF.
#    Format: (upper_bound_inklusif, tarif_persen)
# ==============================================================================
TER_UPPER_AND_RATE: dict[str, list[tuple[int, float]]] = {
    "A": [
        (5_400_000, 0.0),
        (5_650_000, 0.25),
        (5_950_000, 0.5),
        (6_300_000, 0.75),
        (6_750_000, 1.0),
        (7_500_000, 1.25),
        (8_550_000, 1.5),
        (9_650_000, 1.75),
        (10_050_000, 2.0),
        (10_350_000, 2.25),
        (10_700_000, 2.5),
        (11_050_000, 3.0),
        (11_600_000, 3.5),
        (12_500_000, 4.0),
        (13_750_000, 5.0),
        (15_100_000, 6.0),
        (16_950_000, 7.0),
        (19_750_000, 8.0),
        (24_150_000, 9.0),
        (26_450_000, 10.0),
        (28_000_000, 11.0),
        (30_050_000, 12.0),
        (32_400_000, 13.0),
        (35_400_000, 14.0),
        (39_100_000, 15.0),
        (43_850_000, 16.0),
        (47_800_000, 17.0),
        (51_400_000, 18.0),
        (56_300_000, 19.0),
        (62_200_000, 20.0),
        (68_600_000, 21.0),
        (77_500_000, 22.0),
        (89_000_000, 23.0),
        (103_000_000, 24.0),
        (125_000_000, 25.0),
        (157_000_000, 26.0),
        (206_000_000, 27.0),
        (337_000_000, 28.0),
        (454_000_000, 29.0),
        (550_000_000, 30.0),
        (695_000_000, 31.0),
        (910_000_000, 32.0),
        (1_400_000_000, 33.0),
        (OPEN_UPPER_BOUND, 34.0),
    ],
    "B": [
        (6_200_000, 0.0),
        (6_500_000, 0.25),
        (6_850_000, 0.5),
        (7_300_000, 0.75),
        (9_200_000, 1.0),
        (10_750_000, 1.5),
        (11_250_000, 2.0),
        (11_600_000, 2.5),
        (12_600_000, 3.0),
        (13_600_000, 4.0),
        (14_950_000, 5.0),
        (16_400_000, 6.0),
        (18_450_000, 7.0),
        (21_850_000, 8.0),
        (26_000_000, 9.0),
        (27_700_000, 10.0),
        (29_350_000, 11.0),
        (31_450_000, 12.0),
        (33_950_000, 13.0),
        (37_100_000, 14.0),
        (41_100_000, 15.0),
        (45_800_000, 16.0),
        (49_500_000, 17.0),
        (53_800_000, 18.0),
        (58_500_000, 19.0),
        (64_000_000, 20.0),
        (71_000_000, 21.0),
        (80_000_000, 22.0),
        (93_000_000, 23.0),
        (109_000_000, 24.0),
        (129_000_000, 25.0),
        (163_000_000, 26.0),
        (211_000_000, 27.0),
        (374_000_000, 28.0),
        (459_000_000, 29.0),
        (555_000_000, 30.0),
        (704_000_000, 31.0),
        (957_000_000, 32.0),
        (1_405_000_000, 33.0),
        (OPEN_UPPER_BOUND, 34.0),
    ],
    "C": [
        (6_600_000, 0.0),
        (6_950_000, 0.25),
        (7_350_000, 0.5),
        (7_800_000, 0.75),
        (8_850_000, 1.0),
        (9_800_000, 1.25),
        (10_950_000, 1.5),
        (11_200_000, 1.75),
        (12_050_000, 2.0),
        (12_950_000, 3.0),
        (14_150_000, 4.0),
        (15_550_000, 5.0),
        (17_050_000, 6.0),
        (19_500_000, 7.0),
        (22_700_000, 8.0),
        (26_600_000, 9.0),
        (28_100_000, 10.0),
        (30_100_000, 11.0),
        (32_600_000, 12.0),
        (35_400_000, 13.0),
        (38_900_000, 14.0),
        (43_000_000, 15.0),
        (47_400_000, 16.0),
        (51_200_000, 17.0),
        (55_800_000, 18.0),
        (60_400_000, 19.0),
        (66_700_000, 20.0),
        (74_500_000, 21.0),
        (83_200_000, 22.0),
        (95_600_000, 23.0),
        (110_000_000, 24.0),
        (134_000_000, 25.0),
        (169_000_000, 26.0),
        (221_000_000, 27.0),
        (390_000_000, 28.0),
        (463_000_000, 29.0),
        (561_000_000, 30.0),
        (709_000_000, 31.0),
        (965_000_000, 32.0),
        (1_419_000_000, 33.0),
        (OPEN_UPPER_BOUND, 34.0),
    ],
}


def build_and_validate_ter_rows() -> list[tuple[int, str, int, int, float]]:
    """Bangun 125 baris TER inklusif dan terapkan 4 invariant validasi keras."""
    expected_counts = {"A": 44, "B": 40, "C": 41}
    rows: list[tuple[int, str, int, int, float]] = []
    row_id = 1

    for kategori in ("A", "B", "C"):
        brackets = TER_UPPER_AND_RATE[kategori]
        if len(brackets) != expected_counts[kategori]:
            raise ValueError(
                f"Jumlah lapisan TER Kategori {kategori} salah: "
                f"{len(brackets)} != {expected_counts[kategori]}"
            )

        prev_max = -1
        prev_rate = -1.0
        for idx, (max_bruto, tarif) in enumerate(brackets):
            min_bruto = 0 if idx == 0 else prev_max + 1
            if max_bruto <= min_bruto:
                raise ValueError(
                    f"Batas tidak valid pada {kategori}#{idx + 1}: {min_bruto}..{max_bruto}"
                )
            if tarif <= prev_rate:
                raise ValueError(
                    f"Tarif tidak monoton naik pada {kategori}#{idx+1}: {tarif} <= {prev_rate}"
                )
            rows.append((row_id, kategori, min_bruto, max_bruto, tarif))
            row_id += 1
            prev_max = max_bruto
            prev_rate = tarif

        if brackets[0][1] != 0.0 or brackets[-1][1] != 34.0:
            raise ValueError(f"Rentang tarif TER Kategori {kategori} harus 0.0% s.d. 34.0%")
        if brackets[-1][0] != OPEN_UPPER_BOUND:
            raise ValueError(f"Batas atas terakhir Kategori {kategori} harus {OPEN_UPPER_BOUND}")

    # Validasi keberadaan dokumen PP 58/2023 sumber
    pp58_path = RAW_PDF_DIR / "PP Nomor 58 Tahun 2023.pdf"
    if not pp58_path.is_file():
        raise FileNotFoundError(f"PDF resmi tidak ditemukan: {pp58_path}")

    return rows


def map_klu_to_sektor(kode_klu: str) -> str:
    """Petakan kode KLU 5 digit ke 5 sektor resmi Pasal 3 ayat (1) huruf a PMK 105/2025."""
    if kode_klu.startswith(("13", "14")):
        return "Tekstil dan Pakaian Jadi"
    if kode_klu.startswith("151"):
        return "Kulit dan Barang dari Kulit"
    if kode_klu.startswith("152"):
        return "Alas Kaki"
    if kode_klu.startswith("31"):
        return "Furnitur"
    return "Pariwisata"


def _clean_whitespace(text: str | None) -> str:
    if not text:
        return ""
    cleaned = re.sub(r"\s+", " ", text).strip()
    cleaned = re.sub(r"\s+-\s+", "-", cleaned)
    cleaned = re.sub(r"\s+([,.;:])", r"\1", cleaned)
    return cleaned


def extract_klu_dtp_2026_rows() -> list[tuple[str, str, str, int, str]]:
    """Ekstrak seluruh 133 kode KLU resmi dari Lampiran A PMK Nomor 105 Tahun 2025.pdf."""
    pmk105_path = RAW_PDF_DIR / "PMK Nomor 105 Tahun 2025.pdf"
    if not pmk105_path.is_file():
        raise FileNotFoundError(f"PDF resmi tidak ditemukan: {pmk105_path}")

    doc = pymupdf.open(pmk105_path)
    records: list[dict[str, str]] = []

    for pg_idx in range(8, 37):  # Halaman 9 s.d. 37 (Lampiran huruf A)
        page = doc[pg_idx]
        for table in page.find_tables().tables:
            for raw_row in table.extract():
                if not raw_row or len(raw_row) < 5:
                    continue
                col_no = _clean_whitespace(raw_row[0])
                col_kat = _clean_whitespace(raw_row[1])
                col_klu = _clean_whitespace(raw_row[2])
                col_nama = _clean_whitespace(raw_row[3])
                col_desc = _clean_whitespace(raw_row[4])

                # Lewati baris header tabel yang berulang tiap halaman
                if col_no.lower() == "no" or col_klu.lower() == "klu":
                    continue

                if col_no.isdigit():
                    klu_match = re.search(r"\b(\d{5})\b", col_klu)
                    if not klu_match:
                        raise ValueError(
                            f"Kode KLU 5 digit tidak valid di hlm {pg_idx + 1}, "
                            f"No={col_no}: {col_klu}"
                        )
                    records.append(
                        {
                            "no": col_no,
                            "kategori": col_kat,
                            "kode_klu": klu_match.group(1),
                            "nama_industri": col_nama,
                            "deskripsi": col_desc,
                        }
                    )
                elif records:
                    # Baris sambungan dari halaman sebelumnya
                    if col_nama:
                        prev_nama = records[-1]["nama_industri"]
                        records[-1]["nama_industri"] = f"{prev_nama} {col_nama}".strip()
                    if col_desc:
                        prev_desc = records[-1]["deskripsi"]
                        records[-1]["deskripsi"] = f"{prev_desc} {col_desc}".strip()

    doc.close()

    if len(records) != 133:
        raise ValueError(f"Jumlah KLU PMK 105/2025 harus tepat 133, ditemukan {len(records)}")

    seen_codes: set[str] = set()
    rows: list[tuple[str, str, str, int, str]] = []
    for rec in records:
        kode_klu = rec["kode_klu"]
        if kode_klu in seen_codes:
            raise ValueError(f"Kode KLU duplikat terdeteksi: {kode_klu}")
        seen_codes.add(kode_klu)
        sektor = map_klu_to_sektor(kode_klu)
        deskripsi_lengkap = f"{rec['nama_industri']} — {rec['deskripsi']}".strip(" —")
        rows.append(
            (
                kode_klu,
                sektor,
                deskripsi_lengkap,
                1,
                "Lampiran huruf A PMK 105/2025",
            )
        )

    return rows


def write_csv(path: Path, header: list[str], rows: list[tuple]) -> None:
    """Tulis satu berkas CSV seed berencoding UTF-8 beserta header kolomnya."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(header)
        writer.writerows(rows)


def main() -> None:
    """Entrypoint CLI untuk mengekstrak seluruh 5 berkas CSV regulasi ke data/seed_csv/."""
    ter_rows = build_and_validate_ter_rows()
    klu_rows = extract_klu_dtp_2026_rows()

    write_csv(
        SEED_CSV_DIR / "ptkp_reference.csv",
        ["kode_ptkp", "kategori_ter", "nilai_ptkp_tahunan", "deskripsi"],
        PTKP_ROWS,
    )
    write_csv(
        SEED_CSV_DIR / "ter_rates.csv",
        ["id", "kategori", "min_bruto", "max_bruto", "tarif_persen"],
        ter_rows,
    )
    write_csv(
        SEED_CSV_DIR / "ter_daily_rates.csv",
        ["id", "min_bruto", "max_bruto", "tarif_persen", "dasar_hukum"],
        TER_DAILY_ROWS,
    )
    write_csv(
        SEED_CSV_DIR / "pasal17_brackets.csv",
        ["lapisan", "min_pkp", "max_pkp", "tarif_persen"],
        PASAL17_ROWS,
    )
    write_csv(
        SEED_CSV_DIR / "klu_dtp_2026.csv",
        ["kode_klu", "nama_sektor", "deskripsi_klu", "eligible_dtp", "dasar_hukum"],
        klu_rows,
    )

    print("Berhasil menghasilkan 5 berkas CSV resmi di data/seed_csv/:")
    print(f"  - ptkp_reference.csv   : {len(PTKP_ROWS)} baris")
    print(f"  - ter_rates.csv        : {len(ter_rows)} baris (A=44, B=40, C=41)")
    print(f"  - ter_daily_rates.csv  : {len(TER_DAILY_ROWS)} baris (Lampiran huruf D PP 58/2023)")
    print(f"  - pasal17_brackets.csv : {len(PASAL17_ROWS)} baris")
    print(f"  - klu_dtp_2026.csv     : {len(klu_rows)} baris (5 sektor PMK 105/2025)")


if __name__ == "__main__":
    main()
