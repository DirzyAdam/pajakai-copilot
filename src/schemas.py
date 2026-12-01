"""Kontrak data Pydantic terpusat untuk PajakAI Copilot (Input, Router, Tools, & Reflection)."""

from __future__ import annotations

import re
from typing import Literal

from pydantic import BaseModel, Field, field_validator

VALID_PTKP_CODES: tuple[str, ...] = (
    "TK/0",
    "TK/1",
    "TK/2",
    "TK/3",
    "K/0",
    "K/1",
    "K/2",
    "K/3",
)

IntentType = Literal[
    "legal_qa",
    "tax_calculation",
    "dtp_eligibility",
    "clarification_needed",
    "out_of_scope",
]

MasaPajakType = Literal["jan_nov", "desember"]
ReconciliationStatus = Literal["kurang_bayar", "nihil", "lebih_bayar"]
SubjekPajakType = Literal[
    "pegawai_tetap",
    "pegawai_tidak_tetap",
    "bukan_pegawai",
    "ambiguous_lepas_freelancer",
]
SkemaPembayaranType = Literal[
    "bulanan",
    "harian",
    "mingguan_satuan_borongan",
    "per_proyek_jasa",
]
DailyTaxSchemeType = Literal[
    "ter_harian_0",
    "ter_harian_0_5",
    "pasal17_50_persen_harian",
]


class TaxUserInput(BaseModel):
    """Validasi ketat dan sanitasi pesan input pengguna sebelum masuk ke graph."""

    message: str = Field(..., min_length=1, max_length=2000)

    @field_validator("message", mode="before")
    @classmethod
    def sanitize_whitespace(cls, value: object) -> str:
        """Hapus karakter kontrol ASCII dan rapikan spasi berlebih pada input pengguna."""
        if not isinstance(value, str):
            raise ValueError("Pesan input harus berupa teks (str).")
        # Buang karakter kontrol ASCII (null byte, bell, dll.) lalu rapikan spasi
        without_ctrl = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", value)
        cleaned = re.sub(r"\s+", " ", without_ctrl).strip()
        if not cleaned:
            raise ValueError("Pesan input tidak boleh kosong atau hanya berisi spasi.")
        return cleaned


class ExtractedTaxParams(BaseModel):
    """Parameter pajak yang diekstrak dari percakapan pengguna oleh router_node."""

    subjek_pajak: SubjekPajakType = Field(
        default="pegawai_tetap",
        description=(
            "Subjek pajak PPh 21: 'pegawai_tetap', 'pegawai_tidak_tetap' (pekerja harian/"
            "mingguan/satuan/borongan/tidak tetap), 'bukan_pegawai' (freelancer/tenaga ahli/"
            "imbalan jasa bebas), atau 'ambiguous_lepas_freelancer' bila istilah campuran."
        ),
    )
    skema_pembayaran: SkemaPembayaranType = Field(
        default="bulanan",
        description=(
            "Skema pembayaran penghasilan: 'bulanan', 'harian' (nominal per hari), "
            "'mingguan_satuan_borongan' (upah beberapa hari/borongan), atau 'per_proyek_jasa'."
        ),
    )
    gaji_bruto: float | None = Field(
        default=None,
        description=(
            "Penghasilan bruto utama: gaji bulanan (Pegawai Tetap / Tidak Tetap bulanan), "
            "upah harian atau total borongan (Pegawai Tidak Tetap), atau imbalan jasa bruto "
            "(Bukan Pegawai) dalam IDR atau valuta asing sesuai currency_code."
        ),
    )
    tunjangan_atau_thr: float = Field(
        default=0.0,
        description="Tambahan penghasilan bruto tidak teratur pada bulan berjalan (THR/bonus).",
    )
    jumlah_hari_kerja: int | None = Field(
        default=None,
        description=(
            "Jumlah hari kerja eksplisit (mis. 5 hari borongan atau 20 hari kerja). "
            "Biarkan null bila harus dihitung Python dari periode_bulan & periode_tahun."
        ),
    )
    is_nominal_per_hari: bool = Field(
        default=False,
        description=(
            "True jika gaji_bruto yang disebutkan pengguna adalah nominal per hari "
            "(mis. Rp 210.000/hari), bukan total bulanan/proyek."
        ),
    )
    periode_bulan: int | None = Field(
        default=None,
        description="Nomor bulan kalender (1-12, mis. 11 untuk November) jika disebut pengguna.",
    )
    periode_tahun: int | None = Field(
        default=None,
        description="Tahun kalender Masehi (mis. 2026) jika disebut pengguna atau konteks relatif.",
    )
    hari_kerja_per_minggu: int | None = Field(
        default=None,
        description="Jadwal jumlah hari kerja per minggu (1-7, mis. 5 untuk Senin-Jumat).",
    )
    hari_libur_mingguan: list[str] | None = Field(
        default=None,
        description="Daftar nama hari libur mingguan opsional (mis. ['Sabtu', 'Minggu']).",
    )
    jumlah_hari_tidak_masuk: int = Field(
        default=0,
        description="Jumlah hari cuti/izin/tidak masuk kerja tambahan dalam bulan tersebut (>= 0).",
    )
    potong_libur_nasional: bool = Field(
        default=False,
        description="True jika pengguna secara eksplisit meminta libur nasional ikut dipotong.",
    )
    biaya_pengurang_jasa: int = Field(
        default=0,
        description=(
            "Biaya tenaga kerja/material/pihak ketiga yang dipisahkan dalam kontrak & faktur "
            "untuk jasa non-katering Bukan Pegawai (PMK 168/2023 Pasal 12 ayat (4) huruf b)."
        ),
    )
    is_jasa_katering: bool = Field(
        default=False,
        description="True khusus jika Bukan Pegawai memberikan jasa katering (bruto penuh).",
    )
    status_ptkp: str | None = Field(
        default=None,
        description="Kode status PTKP (TK/0, TK/1, TK/2, TK/3, K/0, K/1, K/2, K/3).",
    )
    masa_pajak: MasaPajakType = Field(
        default="jan_nov",
        description="Masa pajak: 'jan_nov' (TER bulanan) atau 'desember' (rekonsiliasi Pasal 17).",
    )
    kode_klu: str | None = Field(
        default=None,
        description="Kode KLU 5 digit pemberi kerja untuk pengecekan insentif DTP 2026.",
    )
    bruto_tahunan: int | None = Field(
        default=None,
        description="Total penghasilan bruto setahun (khusus rekonsiliasi Masa Pajak Desember).",
    )
    iuran_pensiun_bulanan: int = Field(
        default=0,
        description="Iuran pensiun/THT dibayar sendiri per bulan (IDR).",
    )
    iuran_pensiun_tahunan: int | None = Field(
        default=None,
        description="Total iuran pensiun/THT dibayar sendiri setahun (IDR).",
    )
    zakat_tahunan: int = Field(
        default=0,
        description="Total zakat/sumbangan keagamaan wajib setahun melalui pemberi kerja (IDR).",
    )
    jumlah_bulan_bekerja: int | None = Field(
        default=12,
        description="Jumlah bulan bekerja dalam tahun pajak (1-12) untuk batas Biaya Jabatan.",
    )
    total_pph21_dipotong_jan_nov: int | None = Field(
        default=None,
        description="Total PPh 21 yang telah dipotong pada masa pajak Januari-November (IDR).",
    )

    @field_validator("status_ptkp", mode="before")
    @classmethod
    def normalize_ptkp(cls, value: object) -> str | None:
        """Normalisasi kode PTKP ke huruf kapital tanpa spasi (mis. `'k/1 '` -> `'K/1'`)."""
        if value is None:
            return None
        cleaned = str(value).strip().upper().replace(" ", "")
        return cleaned or None

    @field_validator("kode_klu", mode="before")
    @classmethod
    def normalize_klu(cls, value: object) -> str | None:
        """Bersihkan spasi di sekeliling kode KLU 5 digit."""
        if value is None:
            return None
        cleaned = str(value).strip()
        return cleaned or None


class RouterDecision(BaseModel):
    """Output terstruktur dari router_node untuk mengarahkan alur StateGraph."""

    intent: IntentType = Field(
        ...,
        description=(
            "Klasifikasi niat: legal_qa, tax_calculation, dtp_eligibility, "
            "clarification_needed, atau out_of_scope."
        ),
    )
    missing_fields: list[str] = Field(
        default_factory=list,
        description="Daftar parameter wajib yang belum diberikan pengguna (mis. ['status_ptkp']).",
    )
    invalid_inputs: list[str] = Field(
        default_factory=list,
        description="Daftar input rusak/tidak valid (mis. gaji negatif atau PTKP K/9).",
    )
    needs_fx_conversion: bool = Field(
        default=False,
        description="True jika gaji disebutkan dalam valuta asing selain IDR (USD, SGD, EUR, dll).",
    )
    currency_code: str | None = Field(
        default=None,
        description="Kode mata uang ISO 4217 3 huruf (mis. 'USD', 'SGD', 'EUR') jika valas.",
    )
    extracted_params: ExtractedTaxParams | None = Field(
        default=None,
        description="Parameter pajak terstruktur yang berhasil diekstrak dari percakapan.",
    )
    reasoning_brief: str = Field(
        default="",
        description="Alasan singkat (1 kalimat) atas keputusan routing untuk observabilitas.",
    )

    @field_validator("currency_code", mode="before")
    @classmethod
    def normalize_currency(cls, value: object) -> str | None:
        """Normalisasi kode mata uang ISO 4217 menjadi huruf kapital."""
        if value is None:
            return None
        cleaned = str(value).strip().upper()
        return cleaned or None


class ReflectionAudit(BaseModel):
    """Output terstruktur dari reflector_node untuk mengaudit konsistensi angka & sitasi."""

    is_approved: bool = Field(
        ...,
        description="True hanya jika seluruh angka konsisten DAN seluruh sitasi berdasar konteks.",
    )
    math_consistent: bool = Field(
        ...,
        description="True jika seluruh nominal Rp dan persentase cocok 100% dengan output Python.",
    )
    citations_grounded: bool = Field(
        ...,
        description="True jika setiap nomor PP/PMK dan pasal benar-benar ada pada konteks.",
    )
    revision_feedback: str | None = Field(
        default=None,
        description="Instruksi perbaikan konkret bagi synthesizer_node apabila is_approved=False.",
    )


# ==============================================================================
# Kontrak Output Deterministik Tools (Calculators & Frankfurter FX API)
# ==============================================================================
class TERMonthlyResult(BaseModel):
    """Hasil deterministik kalkulasi PPh 21 Bulanan (Masa Pajak Jan-Nov, PP 58/2023)."""

    calc_type: Literal["ter_monthly"] = "ter_monthly"
    status_ptkp: str
    kategori_ter: Literal["A", "B", "C"]
    gaji_bruto_bulanan: int
    tunjangan_atau_thr: int
    total_bruto_bulanan: int
    min_bruto_lapisan: int
    max_bruto_lapisan: int
    tarif_ter_persen: float
    pph21_bulanan: int
    take_home_pay_estimasi: int
    dasar_hukum: str = "PP 58/2023 & PMK 168/2023"


class Pasal17BracketBreakdown(BaseModel):
    """Rincian perhitungan satu lapisan tarif progresif Pasal 17 ayat (1) huruf a UU HPP."""

    lapisan: int
    tarif_persen: float
    pkp_terkena: int
    pph21_lapisan: int


class DecemberReconciliationResult(BaseModel):
    """Hasil deterministik rekonsiliasi PPh 21 Masa Pajak Terakhir Desember (PMK 168/2023)."""

    calc_type: Literal["december_reconciliation"] = "december_reconciliation"
    status_ptkp: str
    nilai_ptkp_tahunan: int
    bruto_tahunan: int
    jumlah_bulan_bekerja: int
    biaya_jabatan: int
    iuran_pensiun_tahunan: int
    zakat_tahunan: int
    penghasilan_neto_tahunan: int
    pkp_tahunan: int
    breakdown_lapisan: list[Pasal17BracketBreakdown]
    pph21_terutang_tahunan: int
    total_pph21_dipotong_jan_nov: int
    pph21_desember: int
    status_rekonsiliasi: ReconciliationStatus
    catatan_rekonsiliasi: str
    dasar_hukum: str = "PMK 168/2023 Pasal 10, Pasal 15, Pasal 21 & Pasal 17 UU HPP"


class WorkingDaysCalendarResult(BaseModel):
    """Hasil deterministik perhitungan hari kerja kalender bulanan berbasis Python stdlib."""

    tahun: int
    bulan: int
    nama_bulan: str
    total_hari_kalender: int
    hari_kerja_per_minggu: int
    hari_libur_mingguan: list[str] = Field(default_factory=list)
    rincian_akhir_pekan: dict[str, int] = Field(default_factory=dict)
    katalog_libur_tersedia: bool = True
    hari_libur_nasional_pada_hari_kerja: list[dict[str, str]] = Field(default_factory=list)
    potong_libur_nasional: bool = False
    jumlah_hari_tidak_masuk: int = 0
    hari_kerja_efektif: int
    catatan_kalender: str


class NonPermanentDailyResult(BaseModel):
    """Hasil deterministik PPh 21 Pegawai Tidak Tetap tidak dibayar bulanan (TER Harian)."""

    calc_type: Literal["ter_daily"] = "ter_daily"
    subjek_pajak: Literal["pegawai_tidak_tetap"] = "pegawai_tidak_tetap"
    skema_pembayaran: Literal["harian", "mingguan_satuan_borongan"]
    total_bruto: int
    jumlah_hari_kerja: int
    rata_rata_bruto_harian: int
    skema_tarif: DailyTaxSchemeType
    tarif_ter_harian_persen: float | None = None
    dpp_harian: int | None = None
    breakdown_lapisan: list[Pasal17BracketBreakdown] = Field(default_factory=list)
    pph21_per_hari: int
    pph21_total: int
    take_home_pay_per_hari: int
    take_home_pay_total: int
    periode_kalender: WorkingDaysCalendarResult | None = None
    catatan_kepatuhan: str
    dasar_hukum: str = (
        "PP 58/2023 Pasal 2 & Lampiran huruf D; "
        "PMK 168/2023 Pasal 12 ayat (2) & Pasal 16 ayat (2)"
    )


class NonEmployeeResult(BaseModel):
    """Hasil deterministik PPh 21 Bukan Pegawai / Freelancer / Tenaga Ahli (PMK 168/2023)."""

    calc_type: Literal["bukan_pegawai"] = "bukan_pegawai"
    subjek_pajak: Literal["bukan_pegawai"] = "bukan_pegawai"
    penghasilan_bruto: int
    tarif_per_hari: int | None = None
    jumlah_hari_kerja: int | None = None
    periode_kalender: WorkingDaysCalendarResult | None = None
    biaya_pengurang_jasa: int = 0
    is_jasa_katering: bool = False
    bruto_dasar: int
    dpp_50_persen: int
    breakdown_lapisan: list[Pasal17BracketBreakdown]
    pph21_terutang: int
    tarif_efektif_persen: float
    take_home_pay_estimasi: int
    catatan_klasifikasi_subjek: str | None = None
    catatan_kepatuhan: str
    dasar_hukum: str = (
        "PMK 168/2023 Pasal 12 ayat (3)-(4), Pasal 16 ayat (3), & Pasal 17 ayat (1) huruf a UU HPP"
    )


class DTPEligibilityResult(BaseModel):
    """Hasil deterministik evaluasi kelayakan insentif PPh 21 DTP 2026 (PMK 105/2025)."""

    calc_type: Literal["dtp_2026"] = "dtp_2026"
    subjek_pajak: Literal["pegawai_tetap", "pegawai_tidak_tetap", "bukan_pegawai"] = "pegawai_tetap"
    skema_pembayaran: SkemaPembayaranType = "bulanan"
    jumlah_hari_kerja: int = 1
    kode_klu: str
    klu_ditemukan: bool
    nama_sektor: str | None
    deskripsi_klu: str | None
    bruto_tetap_teratur: int
    penghasilan_tidak_teratur: int
    batas_maksimal_bruto_dtp: int = 10_000_000
    status_ptkp: str | None = None
    is_klu_eligible: bool
    is_salary_eligible: bool
    is_eligible_dtp: bool
    alasan: str
    simulasi_ter: TERMonthlyResult | None = None
    simulasi_ter_harian: NonPermanentDailyResult | None = None
    simulasi_bukan_pegawai: NonEmployeeResult | None = None
    pph21_ditanggung_pemerintah: int
    pph21_ditanggung_pemerintah_per_hari: int | None = None
    pph21_dipotong_pegawai: int
    take_home_pay_bersih: int
    dasar_hukum: str = "PMK 105/2025 Pasal 2, Pasal 3, Pasal 4, Pasal 5 & Lampiran huruf A"


class FXConversionResult(BaseModel):
    """Hasil terstruktur konversi valuta asing ke IDR melalui Frankfurter API."""

    success: bool
    base_currency: str
    target_currency: str = "IDR"
    amount_original: float
    exchange_rate: float | None = None
    amount_idr: int | None = None
    rate_date: str | None = None
    from_cache: bool = False
    source: str = "Frankfurter API (kurs referensi harian ECB)"
    disclaimer: str = (
        "Kurs menggunakan referensi harian ECB melalui Frankfurter API untuk simulasi. "
        "Pemotongan pajak resmi mengacu pada Kurs Pajak KMK mingguan Kementerian Keuangan."
    )
    error_message: str | None = None
    fallback_instruction: str | None = None
