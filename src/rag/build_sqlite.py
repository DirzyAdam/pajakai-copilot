"""Bangun database SQLite data/pajak.db secara deterministik dari 5 berkas CSV resmi."""

from __future__ import annotations

import csv
import sqlite3
from pathlib import Path

from src.config import PROJECT_ROOT, get_settings

SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE ptkp_reference (
    kode_ptkp TEXT PRIMARY KEY,
    kategori_ter TEXT NOT NULL CHECK (kategori_ter IN ('A', 'B', 'C')),
    nilai_ptkp_tahunan INTEGER NOT NULL CHECK (nilai_ptkp_tahunan > 0),
    deskripsi TEXT NOT NULL
);

CREATE TABLE ter_rates (
    id INTEGER PRIMARY KEY,
    kategori TEXT NOT NULL CHECK (kategori IN ('A', 'B', 'C')),
    min_bruto INTEGER NOT NULL CHECK (min_bruto >= 0),
    max_bruto INTEGER NOT NULL CHECK (max_bruto >= min_bruto),
    tarif_persen REAL NOT NULL CHECK (tarif_persen >= 0.0 AND tarif_persen <= 100.0)
);

CREATE INDEX idx_ter_rates_lookup ON ter_rates (kategori, min_bruto, max_bruto);

CREATE TABLE ter_daily_rates (
    id INTEGER PRIMARY KEY,
    min_bruto INTEGER NOT NULL CHECK (min_bruto >= 0),
    max_bruto INTEGER NOT NULL CHECK (max_bruto >= min_bruto),
    tarif_persen REAL NOT NULL CHECK (tarif_persen >= 0.0 AND tarif_persen <= 100.0),
    dasar_hukum TEXT NOT NULL
);

CREATE INDEX idx_ter_daily_lookup ON ter_daily_rates (min_bruto, max_bruto);

CREATE TABLE pasal17_brackets (
    lapisan INTEGER PRIMARY KEY,
    min_pkp INTEGER NOT NULL CHECK (min_pkp >= 0),
    max_pkp INTEGER NOT NULL CHECK (max_pkp >= min_pkp),
    tarif_persen REAL NOT NULL CHECK (tarif_persen > 0.0 AND tarif_persen <= 100.0)
);

CREATE TABLE klu_dtp_2026 (
    kode_klu TEXT PRIMARY KEY,
    nama_sektor TEXT NOT NULL,
    deskripsi_klu TEXT NOT NULL,
    eligible_dtp INTEGER NOT NULL CHECK (eligible_dtp IN (0, 1)),
    dasar_hukum TEXT NOT NULL
);

CREATE INDEX idx_klu_sektor ON klu_dtp_2026 (nama_sektor);
"""


def _read_csv_rows(csv_path: Path) -> list[dict[str, str]]:
    if not csv_path.is_file():
        raise FileNotFoundError(
            f"File CSV sumber tidak ditemukan: {csv_path}. "
            "Jalankan scripts/extract_seed_csvs.py terlebih dulu."
        )
    with csv_path.open("r", encoding="utf-8", newline="") as fh:
        return list(csv.DictReader(fh))


def build_sqlite_db(
    seed_csv_dir: Path | None = None,
    db_path: Path | None = None,
) -> dict[str, int]:
    """Bangun ulang data/pajak.db dari CSV dan kembalikan jumlah baris per tabel."""
    settings = get_settings()
    csv_dir = seed_csv_dir or (PROJECT_ROOT / "data" / "seed_csv")
    target_db = db_path or (PROJECT_ROOT / settings.sqlite_db_path)
    target_db.parent.mkdir(parents=True, exist_ok=True)

    # Bangun ke berkas sementara dulu lalu ganti secara atomik
    tmp_db = target_db.with_suffix(".db.tmp")
    if tmp_db.exists():
        tmp_db.unlink()

    ptkp_rows = _read_csv_rows(csv_dir / "ptkp_reference.csv")
    ter_rows = _read_csv_rows(csv_dir / "ter_rates.csv")
    ter_daily_rows = _read_csv_rows(csv_dir / "ter_daily_rates.csv")
    p17_rows = _read_csv_rows(csv_dir / "pasal17_brackets.csv")
    klu_rows = _read_csv_rows(csv_dir / "klu_dtp_2026.csv")

    conn = sqlite3.connect(tmp_db)
    try:
        conn.executescript(SCHEMA_SQL)

        conn.executemany(
            """
            INSERT INTO ptkp_reference (kode_ptkp, kategori_ter, nilai_ptkp_tahunan, deskripsi)
            VALUES (?, ?, ?, ?)
            """,
            [
                (
                    r["kode_ptkp"],
                    r["kategori_ter"],
                    int(r["nilai_ptkp_tahunan"]),
                    r["deskripsi"],
                )
                for r in ptkp_rows
            ],
        )

        conn.executemany(
            """
            INSERT INTO ter_rates (id, kategori, min_bruto, max_bruto, tarif_persen)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    int(r["id"]),
                    r["kategori"],
                    int(r["min_bruto"]),
                    int(r["max_bruto"]),
                    float(r["tarif_persen"]),
                )
                for r in ter_rows
            ],
        )

        conn.executemany(
            """
            INSERT INTO ter_daily_rates (id, min_bruto, max_bruto, tarif_persen, dasar_hukum)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    int(r["id"]),
                    int(r["min_bruto"]),
                    int(r["max_bruto"]),
                    float(r["tarif_persen"]),
                    r["dasar_hukum"],
                )
                for r in ter_daily_rows
            ],
        )

        conn.executemany(
            """
            INSERT INTO pasal17_brackets (lapisan, min_pkp, max_pkp, tarif_persen)
            VALUES (?, ?, ?, ?)
            """,
            [
                (
                    int(r["lapisan"]),
                    int(r["min_pkp"]),
                    int(r["max_pkp"]),
                    float(r["tarif_persen"]),
                )
                for r in p17_rows
            ],
        )

        conn.executemany(
            """
            INSERT INTO klu_dtp_2026
                (kode_klu, nama_sektor, deskripsi_klu, eligible_dtp, dasar_hukum)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    r["kode_klu"],
                    r["nama_sektor"],
                    r["deskripsi_klu"],
                    int(r["eligible_dtp"]),
                    r["dasar_hukum"],
                )
                for r in klu_rows
            ],
        )

        conn.commit()
        conn.execute("VACUUM;")

        counts = {}
        for table in (
            "ptkp_reference",
            "ter_rates",
            "ter_daily_rates",
            "pasal17_brackets",
            "klu_dtp_2026",
        ):
            cur = conn.execute(f"SELECT COUNT(*) FROM {table};")
            counts[table] = int(cur.fetchone()[0])
    finally:
        conn.close()

    tmp_db.replace(target_db)
    return counts


def main() -> None:
    """Entrypoint CLI untuk membangun ulang database SQLite data/pajak.db."""
    counts = build_sqlite_db()
    print("Database SQLite berhasil dibangun di data/pajak.db:")
    for table, count in counts.items():
        print(f"  - {table:<18s}: {count} baris")


if __name__ == "__main__":
    main()
