"""Code Delegation: Kalkulator PPh 21 deterministik berpresisi Decimal (PP 58/PMK 168/PMK 105)."""

from __future__ import annotations

import math
from decimal import Decimal
from pathlib import Path
from typing import Literal

from src.rag.sql_engine import (
    get_pasal17_brackets,
    lookup_klu_dtp,
    lookup_ptkp,
    lookup_ter_daily_rate,
    lookup_ter_rate,
)
from src.schemas import (
    VALID_PTKP_CODES,
    DailyTaxSchemeType,
    DecemberReconciliationResult,
    DTPEligibilityResult,
    NonEmployeeResult,
    NonPermanentDailyResult,
    Pasal17BracketBreakdown,
    ReconciliationStatus,
    SkemaPembayaranType,
    TERMonthlyResult,
    WorkingDaysCalendarResult,
)

DTP_2026_MAX_FIXED_GROSS = 10_000_000
DTP_2026_MAX_DAILY_NON_PERM_GROSS = 500_000
TER_DAILY_HALF_PERCENT_MAX = 2_500_000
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


def _apply_pasal17_brackets(
    taxable_base: int,
    *,
    db_path: Path | None = None,
) -> tuple[int, list[Pasal17BracketBreakdown]]:
    """Hitung pajak progresif 5 lapisan Pasal 17 ayat (1) huruf a UU HPP presisi Decimal."""
    brackets = get_pasal17_brackets(db_path=db_path)
    remaining = max(0, int(taxable_base))
    prev_cap = 0
    total_tax_dec = Decimal(0)
    breakdown: list[Pasal17BracketBreakdown] = []

    for idx, br in enumerate(brackets):
        if remaining <= 0:
            break
        is_last = idx == len(brackets) - 1
        max_pkp = int(br["max_pkp"])
        taxable_in_band = remaining if is_last else min(remaining, max_pkp - prev_cap)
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
        remaining -= taxable_in_band
        prev_cap = max_pkp

    return math.floor(total_tax_dec), breakdown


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

    pph21_tahunan, breakdown = _apply_pasal17_brackets(pkp_tahunan, db_path=db_path)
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


def calculate_pph21_pegawai_tidak_tetap_harian(
    penghasilan_bruto: int | float,
    *,
    jumlah_hari_kerja: int = 1,
    is_upah_per_hari: bool = True,
    periode_kalender: WorkingDaysCalendarResult | None = None,
    db_path: Path | None = None,
) -> NonPermanentDailyResult:
    """Hitung PPh 21 Pegawai Tidak Tetap (Tenaga Kerja Lepas) tidak dibayar bulanan.

    Mengacu pada PP 58/2023 Pasal 2 & Lampiran huruf D serta PMK 168/2023 Pasal 12 ayat (2),
    Pasal 16 ayat (2), dan Lampiran IV.1:
    - Rata-rata bruto sehari <= Rp 450.000         -> TER Harian 0%.
    - Rata-rata bruto sehari > 450 rb s.d. 2,5 jt  -> TER Harian 0,5% x bruto sehari.
    - Rata-rata bruto sehari > Rp 2.500.000        -> Tarif Pasal 17 x (50% x bruto sehari).

    Args:
        penghasilan_bruto: Upah harian (jika is_upah_per_hari=True) atau total upah mingguan/
            satuan/borongan selama periode kerja (jika is_upah_per_hari=False), IDR >= 0.
        jumlah_hari_kerja: Jumlah hari kerja penyelesaian pekerjaan (>= 1, default 1).
        is_upah_per_hari: True jika penghasilan_bruto adalah nominal per hari; False jika
            penghasilan_bruto adalah total borongan/mingguan/satuan yang dibagi jumlah_hari_kerja.
        periode_kalender: Hasil opsional `resolve_working_days_in_month()` bila jumlah hari kerja
            dihitung otomatis dari kalender bulan & jadwal kerja mingguan.
        db_path: Path opsional ke database SQLite pajak.db.

    Returns:
        NonPermanentDailyResult berisi rata-rata bruto harian, skema tarif, PPh 21 per hari,
        PPh 21 total, dan estimasi take-home pay.

    Raises:
        TaxValidationError: Jika nominal negatif/non-finite atau jumlah_hari_kerja < 1.
    """
    bruto_int = _to_non_negative_int_rupiah(penghasilan_bruto, "penghasilan_bruto")
    effective_days = (
        periode_kalender.hari_kerja_efektif
        if periode_kalender is not None
        else jumlah_hari_kerja
    )
    if isinstance(effective_days, bool) or not isinstance(effective_days, int):
        raise TaxValidationError("jumlah_hari_kerja wajib berupa bilangan bulat >= 1.")
    if effective_days < 1:
        raise TaxValidationError(
            f"jumlah_hari_kerja minimal 1 hari (diterima: {effective_days})."
        )

    if is_upah_per_hari:
        avg_daily_dec = Decimal(bruto_int)
        rata_rata_harian = bruto_int
        total_bruto = bruto_int * effective_days
        skema_pembayaran: Literal["harian", "mingguan_satuan_borongan"] = "harian"
    else:
        total_bruto = bruto_int
        avg_daily_dec = Decimal(bruto_int) / Decimal(effective_days)
        rata_rata_harian = math.floor(avg_daily_dec)
        skema_pembayaran = "mingguan_satuan_borongan"

    tarif_ter_harian_persen: float | None = None
    dpp_harian: int | None = None
    breakdown: list[Pasal17BracketBreakdown] = []
    skema_tarif: DailyTaxSchemeType

    if avg_daily_dec <= Decimal(TER_DAILY_HALF_PERCENT_MAX):
        # Cek lapisan TER Harian resmi dari SQLite (PP 58/2023 Lampiran huruf D)
        lookup_key = math.ceil(avg_daily_dec)
        daily_row = lookup_ter_daily_rate(lookup_key, db_path=db_path)
        if daily_row is None:
            raise TaxValidationError(
                f"Lapisan TER Harian tidak ditemukan untuk bruto harian Rp {rata_rata_harian:,}."
            )
        tarif_ter_harian_persen = float(daily_row["tarif_persen"])
        skema_tarif = "ter_harian_0" if tarif_ter_harian_persen == 0.0 else "ter_harian_0_5"
        pph21_per_hari = math.floor(
            avg_daily_dec * Decimal(str(tarif_ter_harian_persen)) / Decimal(100)
        )
    else:
        # Pasal 12 ayat (2) huruf b & Pasal 16 ayat (2) huruf b PMK 168/2023:
        # Bruto sehari > Rp 2.500.000 -> Tarif Pasal 17 x (50% x bruto sehari)
        skema_tarif = "pasal17_50_persen_harian"
        dpp_harian = math.floor(avg_daily_dec * Decimal("0.5"))
        pph21_per_hari, breakdown = _apply_pasal17_brackets(dpp_harian, db_path=db_path)

    pph21_total = pph21_per_hari * effective_days
    thp_per_hari = max(0, rata_rata_harian - pph21_per_hari)
    thp_total = max(0, total_bruto - pph21_total)

    if pph21_total == 0:
        catatan = (
            "Karena penghasilan bruto sehari <= Rp 450.000, berlaku TER Harian 0% (tidak ada "
            "potongan PPh 21). Pemberi kerja tetap wajib membuat bukti potong PPh 21 dan "
            "penghasilan tetap dilaporkan dalam SPT Tahunan Orang Pribadi (PMK 168/2023)."
        )
    else:
        catatan = (
            f"PPh 21 yang dipotong pemberi kerja sebesar {_format_rp_id(pph21_per_hari)}/hari "
            f"(total {_format_rp_id(pph21_total)} untuk {effective_days} hari) merupakan "
            "kredit pajak yang dapat diperhitungkan pada SPT Tahunan Orang Pribadi."
        )

    return NonPermanentDailyResult(
        skema_pembayaran=skema_pembayaran,
        total_bruto=total_bruto,
        jumlah_hari_kerja=effective_days,
        rata_rata_bruto_harian=rata_rata_harian,
        skema_tarif=skema_tarif,
        tarif_ter_harian_persen=tarif_ter_harian_persen,
        dpp_harian=dpp_harian,
        breakdown_lapisan=breakdown,
        pph21_per_hari=pph21_per_hari,
        pph21_total=pph21_total,
        take_home_pay_per_hari=thp_per_hari,
        take_home_pay_total=thp_total,
        periode_kalender=periode_kalender,
        catatan_kepatuhan=catatan,
    )


def calculate_pph21_bukan_pegawai(
    penghasilan_bruto: int | float,
    *,
    biaya_pengurang_jasa: int | float = 0,
    is_jasa_katering: bool = False,
    jumlah_hari_kerja: int | None = None,
    is_tarif_per_hari: bool = False,
    periode_kalender: WorkingDaysCalendarResult | None = None,
    sertakan_catatan_tidak_tetap: bool = False,
    db_path: Path | None = None,
) -> NonEmployeeResult:
    """Hitung PPh 21 Bukan Pegawai / Freelancer / Tenaga Ahli sesuai PMK 168/2023.

    Rumus deterministik per masa pajak / penerimaan (non-kumulatif, tanpa PTKP):
        Total Bruto = tarif_harian * hari_kerja (bila is_tarif_per_hari=True) atau bruto proyek
        Bruto Dasar = Total Bruto (atau dikurangi biaya tenaga kerja/material/pihak ketiga)
        DPP         = floor(50% * Bruto Dasar)
        PPh 21      = Tarif Progresif Pasal 17 ayat (1) huruf a UU HPP * DPP

    Args:
        penghasilan_bruto: Imbalan jasa bruto total (jika is_tarif_per_hari=False) atau tarif
            harian (jika is_tarif_per_hari=True), IDR >= 0.
        biaya_pengurang_jasa: Pembayaran upah tenaga kerja yang dipekerjakan, material/barang,
            atau jasa pihak ketiga yang dipisahkan dalam kontrak & didukung faktur (khusus
            jasa selain katering sesuai PMK 168/2023 Pasal 12 ayat (4) huruf b).
        is_jasa_katering: True jika jasa katering (seluruh bruto dihitung tanpa pengurang biaya).
        jumlah_hari_kerja: Jumlah hari kerja opsional (>= 1) untuk agregasi tarif harian.
        is_tarif_per_hari: True jika `penghasilan_bruto` adalah nominal per hari yang perlu
            dikalikan secara deterministik dengan jumlah hari kerja.
        periode_kalender: Hasil opsional `resolve_working_days_in_month()` bila hari kerja
            dihitung otomatis dari bulan, tahun, dan pola hari kerja per minggu.
        sertakan_catatan_tidak_tetap: True bila pengguna menyebut 'freelancer' sekaligus tarif
            harian/jadwal kerja rutin — menambahkan perbandingan deterministik dengan skema
            Pegawai Tidak Tetap (TER Harian) agar pengguna memahami perbedaan pajaknya.
        db_path: Path opsional ke database SQLite pajak.db.

    Returns:
        NonEmployeeResult berisi bruto dasar, DPP 50%, rincian lapisan Pasal 17, PPh 21
        terutang, tarif efektif, estimasi take-home pay, periode kalender, dan catatan hukum.

    Raises:
        TaxValidationError: Jika nominal/hari negatif atau biaya pengurang melebihi bruto.
    """
    raw_bruto_int = _to_non_negative_int_rupiah(penghasilan_bruto, "penghasilan_bruto")
    biaya_int = _to_non_negative_int_rupiah(biaya_pengurang_jasa, "biaya_pengurang_jasa")

    resolved_days: int | None = None
    if periode_kalender is not None:
        resolved_days = periode_kalender.hari_kerja_efektif
    elif jumlah_hari_kerja is not None:
        if isinstance(jumlah_hari_kerja, bool) or not isinstance(jumlah_hari_kerja, int):
            raise TaxValidationError("jumlah_hari_kerja wajib berupa bilangan bulat >= 1.")
        resolved_days = jumlah_hari_kerja

    if resolved_days is not None and resolved_days < 1:
        raise TaxValidationError(
            f"jumlah_hari_kerja minimal 1 hari (diterima: {resolved_days})."
        )

    tarif_per_hari: int | None = None
    if is_tarif_per_hari:
        effective_days = resolved_days if resolved_days is not None else 1
        tarif_per_hari = raw_bruto_int
        bruto_int = tarif_per_hari * effective_days
        resolved_days = effective_days
    else:
        bruto_int = raw_bruto_int

    if not is_jasa_katering and biaya_int > bruto_int:
        raise TaxValidationError(
            "biaya_pengurang_jasa tidak boleh melebihi penghasilan_bruto "
            f"({_format_rp_id(biaya_int)} > {_format_rp_id(bruto_int)})."
        )

    applied_deduction = 0 if is_jasa_katering else biaya_int
    bruto_dasar = bruto_int - applied_deduction
    dpp_50 = math.floor(Decimal(bruto_dasar) * Decimal("0.5"))
    pph21_terutang, breakdown = _apply_pasal17_brackets(dpp_50, db_path=db_path)

    tarif_efektif = (
        float(
            (Decimal(pph21_terutang) * Decimal(100) / Decimal(bruto_int)).quantize(Decimal("0.01"))
        )
        if bruto_int > 0
        else 0.0
    )
    take_home_pay = max(0, bruto_int - pph21_terutang)

    # Perbandingan edukatif deterministik bila freelancer dibayar harian / jadwal kerja rutin
    catatan_klasifikasi: str | None = None
    if sertakan_catatan_tidak_tetap and tarif_per_hari is not None:
        days_cmp = resolved_days or 1
        alt_daily = calculate_pph21_pegawai_tidak_tetap_harian(
            tarif_per_hari,
            jumlah_hari_kerja=days_cmp,
            is_upah_per_hari=True,
            periode_kalender=periode_kalender,
            db_path=db_path,
        )
        if alt_daily.skema_tarif == "ter_harian_0":
            skema_lbl = "TER Harian 0% (karena upah harian <= Rp 450.000/hari)"
        elif alt_daily.skema_tarif == "ter_harian_0_5":
            skema_lbl = "TER Harian 0,5% (upah harian > Rp 450.000 s.d. Rp 2.500.000/hari)"
        else:
            skema_lbl = "Tarif Pasal 17 x 50% bruto harian (upah harian > Rp 2.500.000/hari)"

        selisih_pph = pph21_terutang - alt_daily.pph21_total
        if selisih_pph > 0:
            selisih_txt = (
                f"lebih rendah {_format_rp_id(selisih_pph)} dibandingkan potongan Bukan Pegawai"
            )
        elif selisih_pph < 0:
            selisih_txt = (
                f"lebih tinggi {_format_rp_id(abs(selisih_pph))} dibanding potongan Bukan Pegawai"
            )
        else:
            selisih_txt = "sama besar dengan potongan Bukan Pegawai"

        catatan_klasifikasi = (
            "PENTING — Perbedaan Status Hukum Pajak (Bukan Pegawai/Freelancer vs Pegawai Tidak "
            "Tetap/Pekerja Harian Lepas): Dalam keseharian, pekerjaan berupah harian dengan "
            "jadwal kerja rutin sering disebut 'freelancer', padahal menurut PMK 168/2023 "
            "keduanya adalah subjek pajak berbeda dengan hasil potongan berbeda jauh. "
            "(1) BUKAN PEGAWAI / FREELANCER (Pasal 1 angka 12 PMK 168/2023 — hasil di atas): "
            "berlaku jika Anda pemberi jasa independen di luar hubungan kerja pegawai (bekerja "
            "berdasarkan kontrak proyek/jasa bebas, bukan bawahan/shift perusahaan, umumnya "
            "menagih via invoice jasa) → PPh 21 = "
            f"{_format_rp_id(pph21_terutang)}, gaji bersih = {_format_rp_id(take_home_pay)}. "
            "(2) PEGAWAI TIDAK TETAP / PEKERJA HARIAN LEPAS (Pasal 1 angka 11 PMK 168/2023 & "
            "PP 58/2023 Lampiran huruf D): berlaku jika Anda bekerja berdasarkan kesepakatan "
            "kerja pada pemberi kerja dengan jadwal kerja rutin dan dibayar berdasarkan jumlah "
            f"hari masuk kerja. Dengan upah {_format_rp_id(tarif_per_hari)}/hari selama "
            f"{days_cmp} hari (total {_format_rp_id(alt_daily.total_bruto)}), berlaku "
            f"{skema_lbl} → PPh 21 = {_format_rp_id(alt_daily.pph21_total)} "
            f"({selisih_txt}), gaji bersih = {_format_rp_id(alt_daily.take_home_pay_total)}. "
            "Cara memastikan status Anda: cek kontrak kerja atau kode jenis pemotongan pada "
            "Bukti Potong PPh 21 dari pemberi kerja/klien Anda. Jika Anda sebenarnya tergolong "
            "Pegawai Tidak Tetap, silakan balas 'hitung ulang sebagai Pegawai Tidak Tetap'."
        )

    if is_jasa_katering:
        catatan = (
            "Untuk jasa katering, seluruh penghasilan bruto tanpa pengurang material/tenaga kerja "
            "menjadi dasar DPP 50% (PMK 168/2023 Pasal 12 ayat (4) huruf a). Potongan PPh 21 ini "
            "merupakan kredit pajak dalam SPT Tahunan Orang Pribadi."
        )
    elif applied_deduction > 0:
        catatan = (
            f"Pengurang biaya tenaga kerja/material/pihak ketiga sebesar "
            f"{_format_rp_id(applied_deduction)} sah dikurangkan sepanjang dipisahkan dalam "
            "kontrak dan didukung faktur tagihan (PMK 168/2023 Pasal 12 ayat (4) huruf b). "
            "Potongan PPh 21 menjadi kredit pajak pada SPT Tahunan."
        )
    else:
        catatan = (
            "Pemotongan PPh 21 Bukan Pegawai dihitung per masa pajak/penerimaan tanpa PTKP "
            "(50% x Bruto x Tarif Pasal 17) dan menjadi kredit pajak pada SPT Tahunan Orang "
            "Pribadi (PMK 168/2023 Pasal 12 ayat (3) & Pasal 16 ayat (3))."
        )

    return NonEmployeeResult(
        penghasilan_bruto=bruto_int,
        tarif_per_hari=tarif_per_hari,
        jumlah_hari_kerja=resolved_days,
        periode_kalender=periode_kalender,
        biaya_pengurang_jasa=applied_deduction,
        is_jasa_katering=is_jasa_katering,
        bruto_dasar=bruto_dasar,
        dpp_50_persen=dpp_50,
        breakdown_lapisan=breakdown,
        pph21_terutang=pph21_terutang,
        tarif_efektif_persen=tarif_efektif,
        take_home_pay_estimasi=take_home_pay,
        catatan_klasifikasi_subjek=catatan_klasifikasi,
        catatan_kepatuhan=catatan,
    )


def evaluate_dtp_2026_eligibility(
    bruto_tetap_teratur: int | float,
    status_ptkp: str | None,
    kode_klu: str,
    *,
    penghasilan_tidak_teratur: int | float = 0,
    subjek_pajak: Literal[
        "pegawai_tetap", "pegawai_tidak_tetap", "bukan_pegawai"
    ] = "pegawai_tetap",
    skema_pembayaran: SkemaPembayaranType = "bulanan",
    jumlah_hari_kerja: int = 1,
    is_upah_per_hari: bool = True,
    db_path: Path | None = None,
) -> DTPEligibilityResult:
    """Evaluasi kelayakan insentif PPh 21 DTP Tahun Anggaran 2026 (PMK 105/2025).

    Mendukung Pegawai Tetap (Pasal 4 ayat (2): bruto tetap <= Rp 10 juta/bulan),
    Pegawai Tidak Tetap (Pasal 4 ayat (3): rata-rata upah harian <= Rp 500 ribu/hari
    atau bulanan <= Rp 10 juta/bulan), serta penolakan deterministik bagi Bukan Pegawai
    / Freelancer (Pasal 4 ayat (1) tidak mencakup Bukan Pegawai).

    Args:
        bruto_tetap_teratur: Penghasilan bruto utama (gaji tetap bulanan, upah harian/borongan,
            atau imbalan jasa bruto, IDR >= 0).
        status_ptkp: Kode PTKP resmi (`TK/0` s.d. `K/3`); opsional (`None`) untuk Pegawai
            Tidak Tetap harian/borongan dan Bukan Pegawai.
        kode_klu: Kode Klasifikasi Lapangan Usaha (KLU) 5 digit pemberi kerja (Lampiran huruf A).
        penghasilan_tidak_teratur: Tambahan THR atau bonus bulan berjalan (IDR >= 0).
        subjek_pajak: Jenis subjek PPh 21 (`pegawai_tetap`, `pegawai_tidak_tetap`, `bukan_pegawai`).
        skema_pembayaran: Skema pembayaran (`bulanan`, `harian`, `mingguan_satuan_borongan`,
            atau `per_proyek_jasa`).
        jumlah_hari_kerja: Jumlah hari kerja khusus Pegawai Tidak Tetap harian/borongan (>= 1).
        is_upah_per_hari: True jika `bruto_tetap_teratur` adalah nominal per hari; False jika
            total upah borongan/mingguan/satuan yang dibagi `jumlah_hari_kerja`.
        db_path: Path opsional ke database SQLite pajak.db.

    Returns:
        DTPEligibilityResult berisi status kelayakan, alasan verifikasi, PPh 21 ditanggung
        pemerintah (tunai), PPh 21 dipotong pegawai, dan take-home pay bersih.

    Raises:
        TaxValidationError: Jika nominal tidak valid, kode KLU kosong, atau PTKP wajib ilegal.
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

    # 1. Bukan Pegawai / Freelancer: tidak termasuk penerima DTP 2026 (Pasal 4 ayat (1))
    if subjek_pajak == "bukan_pegawai":
        sim_bp = calculate_pph21_bukan_pegawai(bruto_tetap, db_path=db_path)
        alasan = (
            "TIDAK LAYAK: Sesuai Pasal 4 ayat (1) PMK 105/2025, insentif PPh 21 DTP Tahun 2026 "
            "hanya diberikan kepada Pegawai Tetap tertentu dan Pegawai Tidak Tetap tertentu, "
            "tidak berlaku bagi Bukan Pegawai / Freelancer pemberi jasa bebas. "
            f"PPh 21 dipotong normal sebesar {_format_rp_id(sim_bp.pph21_terutang)}."
        )
        return DTPEligibilityResult(
            subjek_pajak="bukan_pegawai",
            skema_pembayaran="per_proyek_jasa",
            jumlah_hari_kerja=1,
            kode_klu=normalized_klu,
            klu_ditemukan=klu_ditemukan,
            nama_sektor=klu_row["nama_sektor"] if klu_row else None,
            deskripsi_klu=klu_row["deskripsi_klu"] if klu_row else None,
            bruto_tetap_teratur=bruto_tetap,
            penghasilan_tidak_teratur=0,
            batas_maksimal_bruto_dtp=DTP_2026_MAX_FIXED_GROSS,
            status_ptkp=None,
            is_klu_eligible=is_klu_eligible,
            is_salary_eligible=False,
            is_eligible_dtp=False,
            alasan=alasan,
            simulasi_ter=None,
            simulasi_ter_harian=None,
            simulasi_bukan_pegawai=sim_bp,
            pph21_ditanggung_pemerintah=0,
            pph21_ditanggung_pemerintah_per_hari=None,
            pph21_dipotong_pegawai=sim_bp.pph21_terutang,
            take_home_pay_bersih=sim_bp.take_home_pay_estimasi,
        )

    # 2. Pegawai Tidak Tetap Harian / Mingguan / Satuan / Borongan (PMK 105/2025 Pasal 4 ayat (3))
    if subjek_pajak == "pegawai_tidak_tetap" and skema_pembayaran != "bulanan":
        sim_daily = calculate_pph21_pegawai_tidak_tetap_harian(
            bruto_tetap,
            jumlah_hari_kerja=jumlah_hari_kerja,
            is_upah_per_hari=is_upah_per_hari,
            db_path=db_path,
        )
        avg_daily = sim_daily.rata_rata_bruto_harian
        is_salary_eligible = avg_daily <= DTP_2026_MAX_DAILY_NON_PERM_GROSS
        is_eligible_dtp = is_klu_eligible and is_salary_eligible

        if is_eligible_dtp:
            pph_dtp = sim_daily.pph21_total
            pph_dtp_per_hari = sim_daily.pph21_per_hari
            pph_dipotong = 0
            take_home_pay = sim_daily.total_bruto
            alasan = (
                f"LAYAK: Kode KLU {normalized_klu} ({klu_row['nama_sektor']}) terdaftar pada "
                "Lampiran huruf A PMK 105/2025 dan rata-rata upah harian Pegawai Tidak Tetap "
                f"({_format_rp_id(avg_daily)}/hari) tidak melebihi batas Rp 500.000/hari "
                "(Pasal 4 ayat (3) huruf b angka 1 PMK 105/2025)."
            )
        else:
            pph_dtp = 0
            pph_dtp_per_hari = 0
            pph_dipotong = sim_daily.pph21_total
            take_home_pay = sim_daily.take_home_pay_total
            reasons_daily: list[str] = []
            if not is_klu_eligible:
                reasons_daily.append(
                    f"kode KLU {normalized_klu} tidak terdaftar dalam 133 KLU "
                    "Lampiran huruf A PMK 105/2025"
                )
            if not is_salary_eligible:
                reasons_daily.append(
                    f"rata-rata upah harian ({_format_rp_id(avg_daily)}/hari) "
                    "melebihi batas maksimal Rp 500.000/hari (Pasal 4 ayat (3) PMK 105/2025)"
                )
            alasan = "TIDAK LAYAK: " + "; dan ".join(reasons_daily) + "."

        return DTPEligibilityResult(
            subjek_pajak="pegawai_tidak_tetap",
            skema_pembayaran=sim_daily.skema_pembayaran,
            jumlah_hari_kerja=sim_daily.jumlah_hari_kerja,
            kode_klu=normalized_klu,
            klu_ditemukan=klu_ditemukan,
            nama_sektor=klu_row["nama_sektor"] if klu_row else None,
            deskripsi_klu=klu_row["deskripsi_klu"] if klu_row else None,
            bruto_tetap_teratur=avg_daily,
            penghasilan_tidak_teratur=0,
            batas_maksimal_bruto_dtp=DTP_2026_MAX_DAILY_NON_PERM_GROSS,
            status_ptkp=None,
            is_klu_eligible=is_klu_eligible,
            is_salary_eligible=is_salary_eligible,
            is_eligible_dtp=is_eligible_dtp,
            alasan=alasan,
            simulasi_ter=None,
            simulasi_ter_harian=sim_daily,
            simulasi_bukan_pegawai=None,
            pph21_ditanggung_pemerintah=pph_dtp,
            pph21_ditanggung_pemerintah_per_hari=pph_dtp_per_hari,
            pph21_dipotong_pegawai=pph_dipotong,
            take_home_pay_bersih=take_home_pay,
        )

    # 3. Pegawai Tetap atau Pegawai Tidak Tetap Dibayar Bulanan (batas <= Rp 10.000.000/bulan)
    if not status_ptkp:
        raise TaxValidationError(
            f"Status PTKP wajib diisi dengan salah satu kode resmi: {', '.join(VALID_PTKP_CODES)}."
        )
    is_salary_eligible = bruto_tetap <= DTP_2026_MAX_FIXED_GROSS
    is_eligible_dtp = is_klu_eligible and is_salary_eligible

    simulasi_ter = calculate_pph21_ter_monthly(
        bruto_tetap,
        status_ptkp,
        tunjangan_atau_thr=tidak_teratur,
        db_path=db_path,
    )

    label_subjek = (
        "upah bulanan Pegawai Tidak Tetap"
        if subjek_pajak == "pegawai_tidak_tetap"
        else "penghasilan bruto tetap & teratur"
    )
    if is_eligible_dtp:
        pph_dtp = simulasi_ter.pph21_bulanan
        pph_dipotong = 0
        # Pasal 5 ayat (1) PMK 105/2025: PPh 21 DTP dibayarkan tunai oleh pemberi kerja
        take_home_pay = simulasi_ter.total_bruto_bulanan
        alasan = (
            f"LAYAK: Kode KLU {normalized_klu} ({klu_row['nama_sektor']}) terdaftar pada "
            f"Lampiran huruf A PMK 105/2025 dan {label_subjek} "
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
                f"{label_subjek} ({_format_rp_id(bruto_tetap)}) "
                "melebihi batas maksimal Rp 10.000.000"
            )
        alasan = "TIDAK LAYAK: " + "; dan ".join(reasons) + "."

    return DTPEligibilityResult(
        subjek_pajak=subjek_pajak,
        skema_pembayaran="bulanan",
        jumlah_hari_kerja=1,
        kode_klu=normalized_klu,
        klu_ditemukan=klu_ditemukan,
        nama_sektor=klu_row["nama_sektor"] if klu_row else None,
        deskripsi_klu=klu_row["deskripsi_klu"] if klu_row else None,
        bruto_tetap_teratur=bruto_tetap,
        penghasilan_tidak_teratur=tidak_teratur,
        batas_maksimal_bruto_dtp=DTP_2026_MAX_FIXED_GROSS,
        status_ptkp=simulasi_ter.status_ptkp,
        is_klu_eligible=is_klu_eligible,
        is_salary_eligible=is_salary_eligible,
        is_eligible_dtp=is_eligible_dtp,
        alasan=alasan,
        simulasi_ter=simulasi_ter,
        simulasi_ter_harian=None,
        simulasi_bukan_pegawai=None,
        pph21_ditanggung_pemerintah=pph_dtp,
        pph21_ditanggung_pemerintah_per_hari=None,
        pph21_dipotong_pegawai=pph_dipotong,
        take_home_pay_bersih=take_home_pay,
    )
