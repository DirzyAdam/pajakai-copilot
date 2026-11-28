"""Tool perpajakan Indonesia terstruktur untuk diekspos melalui Gradio MCP Server."""

from __future__ import annotations

from typing import Any

from src.rag.vector_store import retrieve_legal_docs
from src.tools.calculators import (
    TaxValidationError,
    calculate_pph21_december_reconciliation,
    calculate_pph21_ter_monthly,
    evaluate_dtp_2026_eligibility,
)

_EDU_DISCLAIMER = (
    "Simulasi edukatif berdasarkan regulasi publik (PP 58/2023, PMK 168/2023, PMK 105/2025), "
    "bukan nasihat pajak resmi yang mengikat."
)


def hitung_pph21_ter(
    gaji_bruto: float,
    status_ptkp: str,
    tunjangan_atau_thr: float = 0.0,
) -> dict[str, Any]:
    """Hitung potongan PPh 21 bulanan Pegawai Tetap (Masa Pajak Jan-Nov) dengan metode TER.

    Menggunakan tabel Tarif Efektif Bulanan (TER Kategori A, B, atau C) resmi pada
    PP Nomor 58 Tahun 2023 dan PMK Nomor 168 Tahun 2023 dengan presisi Decimal.

    Args:
        gaji_bruto: Penghasilan bruto teratur bulanan dalam Rupiah (IDR >= 0).
        status_ptkp: Kode status PTKP resmi (TK/0, TK/1, TK/2, TK/3, K/0, K/1, K/2, atau K/3).
        tunjangan_atau_thr: Tambahan penghasilan bruto tidak teratur bulan berjalan seperti THR
            atau bonus dalam Rupiah (default 0).

    Returns:
        Dictionary berisi status, kategori_ter, total_bruto_bulanan, min_bruto_lapisan,
        max_bruto_lapisan, tarif_ter_persen, pph21_bulanan, take_home_pay_estimasi,
        dasar_hukum, dan disclaimer.
    """
    try:
        res = calculate_pph21_ter_monthly(
            gaji_bruto,
            status_ptkp,
            tunjangan_atau_thr=tunjangan_atau_thr,
        )
        return {**res.model_dump(), "status": "ok", "disclaimer": _EDU_DISCLAIMER}
    except (TaxValidationError, ValueError) as exc:
        return {"status": "validation_error", "message": str(exc)}


def hitung_rekonsiliasi_desember(
    bruto_tahunan: int,
    status_ptkp: str,
    total_pph21_dipotong_jan_nov: int,
    iuran_pensiun_tahunan: int = 0,
    zakat_tahunan: int = 0,
    jumlah_bulan_bekerja: int = 12,
) -> dict[str, Any]:
    """Hitung rekonsiliasi PPh 21 Masa Pajak Terakhir (Desember) dengan tarif Pasal 17 UU HPP.

    Menghitung Biaya Jabatan proporsional (5%, maks Rp 500.000/bulan), pengurang iuran pensiun
    dan zakat resmi, pembulatan PKP ribuan penuh ke bawah, 5 lapisan progresif Pasal 17 (5%-35%),
    serta selisih kurang bayar / nihil / lebih bayar Desember sesuai PMK 168/2023.

    Args:
        bruto_tahunan: Total penghasilan bruto kumulatif setahun dalam Rupiah (IDR >= 0).
        status_ptkp: Kode status PTKP resmi (TK/0, TK/1, TK/2, TK/3, K/0, K/1, K/2, atau K/3).
        total_pph21_dipotong_jan_nov: Akumulasi PPh 21 yang sudah dipotong Januari-November (IDR).
        iuran_pensiun_tahunan: Total iuran pensiun/THT dibayar sendiri setahun (IDR, default 0).
        zakat_tahunan: Total zakat/sumbangan keagamaan wajib melalui pemberi kerja setahun (IDR).
        jumlah_bulan_bekerja: Jumlah bulan bekerja aktif pada tahun pajak (1 sampai 12, default 12).

    Returns:
        Dictionary berisi status, biaya_jabatan, penghasilan_neto_tahunan, nilai_ptkp_tahunan,
        pkp_tahunan, pph21_terutang_tahunan, pph21_desember, status_rekonsiliasi,
        breakdown_lapisan, dasar_hukum, dan disclaimer.
    """
    try:
        res = calculate_pph21_december_reconciliation(
            bruto_tahunan,
            status_ptkp,
            total_pph21_dipotong_jan_nov,
            iuran_pensiun_tahunan=iuran_pensiun_tahunan,
            zakat_tahunan=zakat_tahunan,
            jumlah_bulan_bekerja=jumlah_bulan_bekerja,
        )
        return {**res.model_dump(), "status": "ok", "disclaimer": _EDU_DISCLAIMER}
    except (TaxValidationError, ValueError) as exc:
        return {"status": "validation_error", "message": str(exc)}


def cek_kelayakan_dtp_2026(
    penghasilan_bruto_tetap: float,
    status_ptkp: str,
    kode_klu: str,
    penghasilan_tidak_teratur: float = 0.0,
) -> dict[str, Any]:
    """Verifikasi kelayakan insentif PPh 21 Ditanggung Pemerintah (DTP) Tahun 2026 (PMK 105/2025).

    Mencocokkan kode KLU 5 digit pemberi kerja terhadap 133 kode KLU resmi pada 5 sektor industri
    padat karya/pariwisata di Lampiran huruf A PMK Nomor 105 Tahun 2025 serta batas penghasilan
    bruto tetap dan teratur <= Rp 10.000.000/bulan.

    Args:
        penghasilan_bruto_tetap: Gaji dan tunjangan tetap teratur bulanan dalam Rupiah (IDR >= 0).
        status_ptkp: Kode status PTKP resmi (TK/0, TK/1, TK/2, TK/3, K/0, K/1, K/2, atau K/3).
        kode_klu: Kode Klasifikasi Lapangan Usaha (KLU) 5 digit pemberi kerja (mis. '13111').
        penghasilan_tidak_teratur: Tambahan THR atau bonus bulan berjalan dalam Rupiah (default 0).

    Returns:
        Dictionary berisi status, is_eligible_dtp, alasan, nama_sektor, deskripsi_klu,
        pph21_ditanggung_pemerintah, pph21_dipotong_pegawai, take_home_pay_bersih,
        dasar_hukum, dan disclaimer.
    """
    try:
        res = evaluate_dtp_2026_eligibility(
            penghasilan_bruto_tetap,
            status_ptkp,
            kode_klu,
            penghasilan_tidak_teratur=penghasilan_tidak_teratur,
        )
        return {**res.model_dump(), "status": "ok", "disclaimer": _EDU_DISCLAIMER}
    except (TaxValidationError, ValueError) as exc:
        return {"status": "validation_error", "message": str(exc)}


def cari_pasal_pph21(
    pertanyaan_hukum: str,
    regulasi: str = "",
) -> dict[str, Any]:
    """Cari kutipan pasal regulasi resmi PPh 21 (PP 58/2023, PMK 168/2023, & PMK 105/2025).

    Menggunakan Unified Hybrid Retriever (Neon pgvector HNSW + Postgres FTS RRF dengan
    normalisasi Bahasa Indonesia, serta BM25 lokal untuk mode pengembangan offline)
    untuk mengambil potongan teks pasal paling relevan beserta metadata halaman resmi.

    Args:
        pertanyaan_hukum: Topik atau pertanyaan hukum pajak yang ingin dicari (min 3 karakter).
        regulasi: Filter opsional nama regulasi spesifik ('PP 58/2023', 'PMK 168/2023',
            atau 'PMK 105/2025'; kosongkan untuk mencari di seluruh regulasi).

    Returns:
        Dictionary berisi status, jumlah_hasil, dan daftar hasil kutipan beserta citation.
    """
    cleaned_q = (pertanyaan_hukum or "").strip()
    if len(cleaned_q) < 3 or len(cleaned_q) > 300:
        return {
            "status": "validation_error",
            "message": "pertanyaan_hukum harus terdiri dari 3 hingga 300 karakter.",
        }

    reg_filter = regulasi.strip() if regulasi and regulasi.strip() else None
    if reg_filter is not None and reg_filter not in ("PP 58/2023", "PMK 168/2023", "PMK 105/2025"):
        return {
            "status": "validation_error",
            "message": (
                "Filter regulasi harus salah satu dari 'PP 58/2023', 'PMK 168/2023', "
                "'PMK 105/2025', atau dikosongkan."
            ),
        }

    docs = retrieve_legal_docs(cleaned_q, k=5, regulasi=reg_filter)
    return {
        "status": "ok",
        "query": cleaned_q,
        "regulasi_filter": reg_filter,
        "jumlah_hasil": len(docs),
        "hasil": [
            {
                "citation": d["citation"],
                "regulasi": d["regulasi"],
                "pasal_terdeteksi": d["pasal_terdeteksi"],
                "page": d["page"],
                "retrieval_mode": d.get("retrieval_mode", "pgvector_hybrid_rrf"),
                "kutipan": d["content"],
            }
            for d in docs
        ],
        "disclaimer": _EDU_DISCLAIMER,
    }
