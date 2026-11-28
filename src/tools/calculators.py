"""Code Delegation: Kalkulator PPh 21 deterministik berpresisi Decimal (PP 58/PMK 168/PMK 105)."""

from __future__ import annotations

import math
from decimal import Decimal
from pathlib import Path

from src.rag.sql_engine import (
    get_pasal17_brackets,
    lookup_klu_dtp,
    lookup_ptkp,
    lookup_ter_rate,
)
from src.schemas import (
    VALID_PTKP_CODES,
    DecemberReconciliationResult,
    DTPEligibilityResult,
    Pasal17BracketBreakdown,
    ReconciliationStatus,
    TERMonthlyResult,
)

DTP_2026_MAX_FIXED_GROSS = 10_000_000
BIAYA_JABATAN_RATE = Decimal("0.05")
BIAYA_JABATAN_MAX_PER_MONTH = 500_000
TER_OPEN_UPPER_BOUND = 999_999_999_999


class TaxValidationError(ValueError):
    """Dilempar ketika parameter input kalkulasi pajak tidak valid secara hukum/domain."""


def _format_rp_id(amount: int) -> str:
    """Format nominal Rupiah integer dengan pemisah ribuan titik khas Indonesia."""
    return f"Rp {abs(int(amount)):,}".replace(",", ".")


def _to_non_negative_int_rupiah(value: int | float, field_name: str) -> int:
    """Validasi nominal angka terbatas non-negatif lalu bulatkan ke bawah ke Rupiah utuh."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TaxValidationError(f"Field '{field_name}' wajib berupa angka non-negatif.")
    if not math.isfinite(value):
        raise TaxValidationError(
            f"Field '{field_name}' harus berupa angka terbatas (diterima: {value})."
        )
    dec_val = Decimal(str(value))
    if dec_val < 0:
        raise TaxValidationError(
            f"Field '{field_name}' tidak boleh bernilai negatif (diterima: {value})."
        )
    return math.floor(dec_val)


def _resolve_ptkp(status_ptkp: str, *, db_path: Path | None = None) -> dict:
    """Normalisasi dan verifikasi kode status PTKP terhadap tabel ptkp_reference."""
    if not status_ptkp or not isinstance(status_ptkp, str):
        raise TaxValidationError(
            f"Status PTKP wajib diisi dengan salah satu kode resmi: {', '.join(VALID_PTKP_CODES)}."
        )
    normalized = status_ptkp.strip().upper().replace(" ", "")
    ptkp_row = lookup_ptkp(normalized, db_path=db_path)
    if ptkp_row is None:
        raise TaxValidationError(
            f"Status PTKP '{status_ptkp}' tidak valid. "
            f"Kode PTKP resmi hanya: {', '.join(VALID_PTKP_CODES)}."
        )
    return ptkp_row


def calculate_pph21_ter_monthly(
    bruto_bulanan: int | float,
    status_ptkp: str,
    *,
    tunjangan_atau_thr: int | float = 0,
    db_path: Path | None = None,
) -> TERMonthlyResult:
    """Hitung PPh 21 bulanan (Masa Pajak Jan-Nov) menggunakan TER PP 58/2023.

    Rumus deterministik:
        PPh 21 Bulanan = floor(Total Bruto Bulanan * Tarif TER(Kategori PTKP, Total Bruto))

    Args:
        bruto_bulanan: Gaji dan tunjangan bruto teratur bulanan (IDR >= 0).
        status_ptkp: Kode PTKP resmi (`TK/0` s.d. `K/3`).
        tunjangan_atau_thr: Tambahan THR atau bonus tidak teratur bulan berjalan (IDR >= 0).
        db_path: Path opsional ke database SQLite pajak.db.

    Returns:
        TERMonthlyResult berisi kategori TER, tarif persen, PPh 21 bulanan, dan take-home pay.

    Raises:
        TaxValidationError: Jika nominal negatif/non-finite atau status PTKP tidak valid.
    """
    gaji_int = _to_non_negative_int_rupiah(bruto_bulanan, "bruto_bulanan")
    thr_int = _to_non_negative_int_rupiah(tunjangan_atau_thr, "tunjangan_atau_thr")
    total_bruto = gaji_int + thr_int

    ptkp_row = _resolve_ptkp(status_ptkp, db_path=db_path)
    kategori = ptkp_row["kategori_ter"]

    # Batasi nilai lookup pada lapisan terbuka terakhir (34%) agar nominal > Rp 999M tetap akurat
    lookup_bruto = min(total_bruto, TER_OPEN_UPPER_BOUND)
    ter_row = lookup_ter_rate(kategori, lookup_bruto, db_path=db_path)
    if ter_row is None:
        raise TaxValidationError(
            f"Lapisan TER tidak ditemukan untuk Kategori {kategori} "
            f"dan bruto Rp {total_bruto:,}."
        )

    tarif_persen = float(ter_row["tarif_persen"])
    pph21_exact = Decimal(total_bruto) * Decimal(str(tarif_persen)) / Decimal(100)
    pph21_bulanan = math.floor(pph21_exact)
    take_home_pay = total_bruto - pph21_bulanan

    return TERMonthlyResult(
        status_ptkp=ptkp_row["kode_ptkp"],
        kategori_ter=kategori,
        gaji_bruto_bulanan=gaji_int,
        tunjangan_atau_thr=thr_int,
        total_bruto_bulanan=total_bruto,
        min_bruto_lapisan=int(ter_row["min_bruto"]),
        max_bruto_lapisan=int(ter_row["max_bruto"]),
        tarif_ter_persen=tarif_persen,
        pph21_bulanan=pph21_bulanan,
        take_home_pay_estimasi=take_home_pay,
    )


def calculate_pph21_december_reconciliation(
    bruto_tahunan: int | float,
    status_ptkp: str,
    total_pph21_dipotong_jan_nov: int | float,
    *,
    iuran_pensiun_tahunan: int | float = 0,
    zakat_tahunan: int | float = 0,
    jumlah_bulan_bekerja: int = 12,
    db_path: Path | None = None,
) -> DecemberReconciliationResult:
    """Hitung rekonsiliasi PPh 21 Masa Pajak Terakhir (Desember) sesuai PMK 168/2023 & Pasal 17.

    Args:
        bruto_tahunan: Total penghasilan bruto kumulatif setahun (IDR >= 0).
        status_ptkp: Kode PTKP resmi (`TK/0` s.d. `K/3`).
        total_pph21_dipotong_jan_nov: Akumulasi potongan PPh 21 Masa Pajak Jan-Nov (IDR >= 0).
        iuran_pensiun_tahunan: Total iuran pensiun/THT dibayar sendiri setahun (IDR >= 0).
        zakat_tahunan: Total zakat/sumbangan keagamaan wajib melalui pemberi kerja (IDR >= 0).
        jumlah_bulan_bekerja: Jumlah bulan bekerja aktif pada tahun pajak (1-12).
        db_path: Path opsional ke database SQLite pajak.db.

    Returns:
        DecemberReconciliationResult lengkap dengan Biaya Jabatan, PKP, rincian 5 lapisan
        Pasal 17 UU HPP, PPh 21 Desember, dan status kurang/lebih bayar atau nihil.

    Raises:
        TaxValidationError: Jika input negatif, bulan di luar 1-12, atau PTKP tidak valid.
    """
    bruto_int = _to_non_negative_int_rupiah(bruto_tahunan, "bruto_tahunan")
    dipotong_int = _to_non_negative_int_rupiah(
        total_pph21_dipotong_jan_nov, "total_pph21_dipotong_jan_nov"
    )
    pensiun_int = _to_non_negative_int_rupiah(iuran_pensiun_tahunan, "iuran_pensiun_tahunan")
    zakat_int = _to_non_negative_int_rupiah(zakat_tahunan, "zakat_tahunan")

    if not (1 <= jumlah_bulan_bekerja <= 12):
        raise TaxValidationError(
            f"jumlah_bulan_bekerja harus antara 1 s.d. 12 (diterima: {jumlah_bulan_bekerja})."
        )

    ptkp_row = _resolve_ptkp(status_ptkp, db_path=db_path)
    nilai_ptkp = int(ptkp_row["nilai_ptkp_tahunan"])

    # Biaya Jabatan: 5% dari bruto, maksimal Rp 500.000/bulan (Rp 6.000.000 untuk 12 bulan)
    biaya_jabatan_cap = BIAYA_JABATAN_MAX_PER_MONTH * jumlah_bulan_bekerja
    biaya_jabatan = min(
        math.floor(BIAYA_JABATAN_RATE * Decimal(bruto_int)),
        biaya_jabatan_cap,
    )

    neto_tahunan = max(0, bruto_int - biaya_jabatan - pensiun_int - zakat_int)
    pkp_raw = max(0, neto_tahunan - nilai_ptkp)
    pkp_tahunan = (pkp_raw // 1000) * 1000

    brackets = get_pasal17_brackets(db_path=db_path)
    remaining_pkp = pkp_tahunan
    prev_cap = 0
    total_tax_dec = Decimal(0)
    breakdown: list[Pasal17BracketBreakdown] = []

    for idx, br in enumerate(brackets):
        if remaining_pkp <= 0:
            break
        is_last = idx == len(brackets) - 1
        max_pkp = int(br["max_pkp"])
        taxable_in_band = remaining_pkp if is_last else min(remaining_pkp, max_pkp - prev_cap)
        tarif_persen = float(br["tarif_persen"])
        band_tax_dec = Decimal(taxable_in_band) * Decimal(str(tarif_persen)) / Decimal(100)
        band_tax = math.floor(band_tax_dec)

        breakdown.append(
            Pasal17BracketBreakdown(
                lapisan=int(br["lapisan"]),
                tarif_persen=tarif_persen,
                pkp_terkena=taxable_in_band,
                pph21_lapisan=band_tax,
            )
        )
        total_tax_dec += band_tax_dec
        remaining_pkp -= taxable_in_band
        prev_cap = max_pkp

    pph21_tahunan = math.floor(total_tax_dec)
    pph21_desember = pph21_tahunan - dipotong_int

    status_rekonsiliasi: ReconciliationStatus
    if pph21_desember > 0:
        status_rekonsiliasi = "kurang_bayar"
        catatan = (
            f"Terdapat PPh 21 kurang potong sebesar {_format_rp_id(pph21_desember)} yang wajib "
            "dipotong pada Masa Pajak Desember."
        )
    elif pph21_desember < 0:
        status_rekonsiliasi = "lebih_bayar"
        catatan = (
            f"Terdapat PPh 21 lebih potong sebesar {_format_rp_id(pph21_desember)} yang wajib "
            "dikembalikan oleh pemberi kerja kepada pegawai paling lambat akhir bulan "
            "berikutnya (PMK 168/2023 Pasal 21)."
        )
    else:
        status_rekonsiliasi = "nihil"
        catatan = "PPh 21 Masa Pajak Desember nihil (potongan Jan-Nov sama persis dgn setahun)."

    return DecemberReconciliationResult(
        status_ptkp=ptkp_row["kode_ptkp"],
        nilai_ptkp_tahunan=nilai_ptkp,
        bruto_tahunan=bruto_int,
        jumlah_bulan_bekerja=jumlah_bulan_bekerja,
        biaya_jabatan=biaya_jabatan,
        iuran_pensiun_tahunan=pensiun_int,
        zakat_tahunan=zakat_int,
        penghasilan_neto_tahunan=neto_tahunan,
        pkp_tahunan=pkp_tahunan,
        breakdown_lapisan=breakdown,
        pph21_terutang_tahunan=pph21_tahunan,
        total_pph21_dipotong_jan_nov=dipotong_int,
        pph21_desember=pph21_desember,
        status_rekonsiliasi=status_rekonsiliasi,
        catatan_rekonsiliasi=catatan,
    )


def evaluate_dtp_2026_eligibility(
    bruto_tetap_teratur: int | float,
    status_ptkp: str,
    kode_klu: str,
    *,
    penghasilan_tidak_teratur: int | float = 0,
    db_path: Path | None = None,
) -> DTPEligibilityResult:
    """Evaluasi kelayakan insentif PPh 21 DTP Tahun Anggaran 2026 (PMK 105/2025).

    Args:
        bruto_tetap_teratur: Penghasilan bruto tetap & teratur bulanan (IDR >= 0; batas <= 10 jt).
        status_ptkp: Kode PTKP resmi (`TK/0` s.d. `K/3`).
        kode_klu: Kode KLU 5 digit pemberi kerja pada Lampiran huruf A PMK 105/2025.
        penghasilan_tidak_teratur: Tambahan THR atau bonus bulan berjalan (IDR >= 0).
        db_path: Path opsional ke database SQLite pajak.db.

    Returns:
        DTPEligibilityResult berisi status kelayakan, alasan verifikasi, PPh 21 ditanggung
        pemerintah (tunai), PPh 21 dipotong pegawai, dan take-home pay bersih.

    Raises:
        TaxValidationError: Jika nominal tidak valid, kode KLU kosong, atau PTKP ilegal.
    """
    bruto_tetap = _to_non_negative_int_rupiah(bruto_tetap_teratur, "bruto_tetap_teratur")
    tidak_teratur = _to_non_negative_int_rupiah(
        penghasilan_tidak_teratur, "penghasilan_tidak_teratur"
    )
    if not kode_klu or not isinstance(kode_klu, str) or not kode_klu.strip():
        raise TaxValidationError("Kode KLU 5 digit wajib diisi untuk pengecekan DTP 2026.")

    normalized_klu = kode_klu.strip()
    klu_row = lookup_klu_dtp(normalized_klu, db_path=db_path)
    klu_ditemukan = klu_row is not None
    is_klu_eligible = bool(klu_row and int(klu_row["eligible_dtp"]) == 1)
    is_salary_eligible = bruto_tetap <= DTP_2026_MAX_FIXED_GROSS
    is_eligible_dtp = is_klu_eligible and is_salary_eligible

    simulasi_ter = calculate_pph21_ter_monthly(
        bruto_tetap,
        status_ptkp,
        tunjangan_atau_thr=tidak_teratur,
        db_path=db_path,
    )

    if is_eligible_dtp:
        pph_dtp = simulasi_ter.pph21_bulanan
        pph_dipotong = 0
        # Pasal 5 ayat (1) PMK 105/2025: PPh 21 DTP dibayarkan tunai oleh pemberi kerja
        take_home_pay = simulasi_ter.total_bruto_bulanan
        alasan = (
            f"LAYAK: Kode KLU {normalized_klu} ({klu_row['nama_sektor']}) terdaftar pada "
            "Lampiran huruf A PMK 105/2025 dan penghasilan bruto tetap & teratur "
            f"({_format_rp_id(bruto_tetap)}) tidak melebihi batas Rp 10.000.000."
        )
    else:
        pph_dtp = 0
        pph_dipotong = simulasi_ter.pph21_bulanan
        take_home_pay = simulasi_ter.take_home_pay_estimasi
        reasons: list[str] = []
        if not is_klu_eligible:
            reasons.append(
                f"kode KLU {normalized_klu} tidak terdaftar dalam 133 KLU "
                "Lampiran huruf A PMK 105/2025"
            )
        if not is_salary_eligible:
            reasons.append(
                f"penghasilan bruto tetap & teratur ({_format_rp_id(bruto_tetap)}) "
                "melebihi batas maksimal Rp 10.000.000"
            )
        alasan = "TIDAK LAYAK: " + "; dan ".join(reasons) + "."

    return DTPEligibilityResult(
        kode_klu=normalized_klu,
        klu_ditemukan=klu_ditemukan,
        nama_sektor=klu_row["nama_sektor"] if klu_row else None,
        deskripsi_klu=klu_row["deskripsi_klu"] if klu_row else None,
        bruto_tetap_teratur=bruto_tetap,
        penghasilan_tidak_teratur=tidak_teratur,
        status_ptkp=simulasi_ter.status_ptkp,
        is_klu_eligible=is_klu_eligible,
        is_salary_eligible=is_salary_eligible,
        is_eligible_dtp=is_eligible_dtp,
        alasan=alasan,
        simulasi_ter=simulasi_ter,
        pph21_ditanggung_pemerintah=pph_dtp,
        pph21_dipotong_pegawai=pph_dipotong,
        take_home_pay_bersih=take_home_pay,
    )
