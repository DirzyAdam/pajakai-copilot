"""Tool perpajakan Indonesia terstruktur untuk diekspos melalui Gradio MCP Server."""

from __future__ import annotations

from typing import Any

from src.rag.vector_store import retrieve_legal_docs
from src.tools.calculators import (
    TaxValidationError,
    calculate_pph21_bukan_pegawai,
    calculate_pph21_december_reconciliation,
    calculate_pph21_pegawai_tidak_tetap_harian,
    calculate_pph21_ter_monthly,
    evaluate_dtp_2026_eligibility,
)
from src.tools.calendar_utils import get_today_wib, resolve_working_days_in_month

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
    subjek_pajak: str = "pegawai_tetap",
    skema_pembayaran: str = "bulanan",
    jumlah_hari_kerja: int = 1,
) -> dict[str, Any]:
    """Verifikasi kelayakan insentif PPh 21 Ditanggung Pemerintah (DTP) Tahun 2026 (PMK 105/2025).

    Mencocokkan kode KLU 5 digit pemberi kerja terhadap 133 kode KLU resmi pada 5 sektor industri
    padat karya/pariwisata di Lampiran huruf A PMK Nomor 105 Tahun 2025 serta batas penghasilan
    Pegawai Tetap (<= Rp 10.000.000/bulan) atau Pegawai Tidak Tetap (rata-rata harian
    <= Rp 500.000/hari atau bulanan <= Rp 10.000.000/bulan). Bukan Pegawai tidak berhak DTP 2026.

    Args:
        penghasilan_bruto_tetap: Gaji tetap bulanan, upah harian/borongan, atau imbalan jasa (IDR).
        status_ptkp: Kode PTKP resmi (TK/0 s.d. K/3; boleh '' untuk harian/freelancer).
        kode_klu: Kode Klasifikasi Lapangan Usaha (KLU) 5 digit pemberi kerja (mis. '13111').
        penghasilan_tidak_teratur: Tambahan THR atau bonus bulan berjalan dalam Rupiah (default 0).
        subjek_pajak: Jenis subjek ('pegawai_tetap', 'pegawai_tidak_tetap', atau 'bukan_pegawai').
        skema_pembayaran: Skema pembayaran ('bulanan', 'harian', 'mingguan_satuan_borongan',
            atau 'per_proyek_jasa').
        jumlah_hari_kerja: Jumlah hari kerja untuk Pegawai Tidak Tetap harian/borongan (default 1).

    Returns:
        Dictionary berisi status, is_eligible_dtp, alasan, nama_sektor, deskripsi_klu,
        pph21_ditanggung_pemerintah, pph21_dipotong_pegawai, take_home_pay_bersih,
        dasar_hukum, dan disclaimer.
    """
    valid_subjek = ("pegawai_tetap", "pegawai_tidak_tetap", "bukan_pegawai")
    valid_skema = ("bulanan", "harian", "mingguan_satuan_borongan", "per_proyek_jasa")
    norm_subjek = (subjek_pajak or "pegawai_tetap").strip().lower()
    norm_skema = (skema_pembayaran or "bulanan").strip().lower()
    if norm_subjek not in valid_subjek:
        return {
            "status": "validation_error",
            "message": f"subjek_pajak harus salah satu dari {', '.join(valid_subjek)}.",
        }
    if norm_skema not in valid_skema:
        return {
            "status": "validation_error",
            "message": f"skema_pembayaran harus salah satu dari {', '.join(valid_skema)}.",
        }
    try:
        res = evaluate_dtp_2026_eligibility(
            penghasilan_bruto_tetap,
            (status_ptkp or "").strip() or None,
            kode_klu,
            penghasilan_tidak_teratur=penghasilan_tidak_teratur,
            subjek_pajak=norm_subjek,  # type: ignore[arg-type]
            skema_pembayaran=norm_skema,  # type: ignore[arg-type]
            jumlah_hari_kerja=int(jumlah_hari_kerja or 1),
            is_upah_per_hari=(norm_skema == "harian"),
        )
        return {**res.model_dump(), "status": "ok", "disclaimer": _EDU_DISCLAIMER}
    except (TaxValidationError, ValueError) as exc:
        return {"status": "validation_error", "message": str(exc)}


def hitung_pph21_pegawai_tidak_tetap(
    penghasilan_bruto: float,
    jumlah_hari_kerja: int = 1,
    is_upah_per_hari: bool = True,
    periode_bulan: int = 0,
    periode_tahun: int = 0,
    hari_kerja_per_minggu: int = 5,
    jumlah_hari_tidak_masuk: int = 0,
    potong_libur_nasional: bool = False,
) -> dict[str, Any]:
    """Hitung PPh 21 Pegawai Tidak Tetap / Tenaga Kerja Lepas (harian, mingguan, satuan, borongan).

    Menggunakan Tarif Efektif Harian (TER Harian) resmi pada PP Nomor 58 Tahun 2023 Lampiran
    huruf D (0% s.d. Rp 450.000/hari; 0,5% di atas Rp 450.000 s.d. Rp 2.500.000/hari) serta
    Tarif Progresif Pasal 17 x 50% penghasilan bruto sehari untuk di atas Rp 2.500.000/hari
    sesuai PMK Nomor 168 Tahun 2023 Pasal 12 ayat (2) & Pasal 16 ayat (2), tanpa perlu PTKP.
    Mendukung resolusi hari kerja kalender bulanan deterministik bila `periode_bulan` (1-12) diisi.

    Args:
        penghasilan_bruto: Upah harian (jika is_upah_per_hari=True) atau total upah mingguan/
            satuan/borongan selama periode kerja (jika is_upah_per_hari=False) dalam Rupiah.
        jumlah_hari_kerja: Jumlah hari kerja penyelesaian pekerjaan (>= 1, default 1; otomatis
            diganti hasil kalender bila `periode_bulan` > 0).
        is_upah_per_hari: True jika penghasilan_bruto adalah nominal per hari; False jika
            total upah borongan/mingguan/satuan yang akan dibagi jumlah_hari_kerja.
        periode_bulan: Opsional bulan kalender (1-12; 0 = nonaktif) untuk menghitung hari kerja
            secara deterministik dari kalender bulanan.
        periode_tahun: Opsional tahun kalender (2024-2035; 0 = tahun WIB berjalan).
        hari_kerja_per_minggu: Jadwal hari kerja per minggu (1-7, default 5 untuk Senin-Jumat).
        jumlah_hari_tidak_masuk: Jumlah hari cuti/izin tambahan dalam bulan tersebut (>= 0).
        potong_libur_nasional: Jika True, kurangkan Hari Libur Nasional SKB 3 Menteri pada hari
            kerja untuk tahun yang tersedia di katalog.

    Returns:
        Dictionary berisi status, rata_rata_bruto_harian, skema_tarif, tarif_ter_harian_persen,
        dpp_harian, pph21_per_hari, pph21_total, take_home_pay_per_hari, take_home_pay_total,
        periode_kalender, catatan_kepatuhan, dasar_hukum, dan disclaimer.
    """
    try:
        cal_res = None
        if int(periode_bulan or 0) > 0:
            target_year = (
                int(periode_tahun) if int(periode_tahun or 0) > 0 else get_today_wib().year
            )
            cal_res = resolve_working_days_in_month(
                target_year,
                int(periode_bulan),
                hari_kerja_per_minggu=int(hari_kerja_per_minggu),
                jumlah_hari_tidak_masuk=int(jumlah_hari_tidak_masuk),
                potong_libur_nasional=bool(potong_libur_nasional),
            )
        res = calculate_pph21_pegawai_tidak_tetap_harian(
            penghasilan_bruto,
            jumlah_hari_kerja=int(jumlah_hari_kerja),
            is_upah_per_hari=bool(is_upah_per_hari),
            periode_kalender=cal_res,
        )
        return {**res.model_dump(), "status": "ok", "disclaimer": _EDU_DISCLAIMER}
    except (TaxValidationError, ValueError) as exc:
        return {"status": "validation_error", "message": str(exc)}


def hitung_pph21_bukan_pegawai(
    penghasilan_bruto: float,
    biaya_pengurang_jasa: float = 0.0,
    is_jasa_katering: bool = False,
    is_tarif_per_hari: bool = False,
    jumlah_hari_kerja: int = 1,
    periode_bulan: int = 0,
    periode_tahun: int = 0,
    hari_kerja_per_minggu: int = 5,
    jumlah_hari_tidak_masuk: int = 0,
    potong_libur_nasional: bool = False,
) -> dict[str, Any]:
    """Hitung PPh 21 Bukan Pegawai / Freelancer / Tenaga Ahli / Pekerja Bebas (PMK 168/2023).

    Menghitung Dasar Pengenaan Pajak (DPP) sebesar 50% dari penghasilan bruto dasar dikalikan
    Tarif Progresif Pasal 17 ayat (1) huruf a UU HPP per masa pajak/penerimaan tanpa PTKP
    sesuai PMK Nomor 168 Tahun 2023 Pasal 12 ayat (3)-(4) dan Pasal 16 ayat (3). Mendukung
    agregasi tarif harian x hari kerja kalender bulanan deterministik saat `periode_bulan` diisi.

    Args:
        penghasilan_bruto: Total imbalan jasa bruto (atau tarif per hari jika `is_tarif_per_hari`
            bernilai True / `periode_bulan` > 0) dalam Rupiah (IDR >= 0).
        biaya_pengurang_jasa: Biaya upah tenaga kerja yang dipekerjakan, material/barang, atau
            jasa pihak ketiga yang dipisahkan kontrak & didukung faktur (khusus non-katering).
        is_jasa_katering: True jika jasa katering (seluruh bruto dikenakan tanpa pengurang biaya).
        is_tarif_per_hari: True jika `penghasilan_bruto` merupakan tarif harian untuk dikalikan
            secara deterministik dengan jumlah hari kerja.
        jumlah_hari_kerja: Jumlah hari kerja manual (>= 1, default 1) saat `is_tarif_per_hari=True`.
        periode_bulan: Opsional bulan kalender (1-12; 0 = nonaktif) untuk menghitung hari kerja
            secara deterministik dari kalender bulanan.
        periode_tahun: Opsional tahun kalender (2024-2035; 0 = tahun WIB berjalan).
        hari_kerja_per_minggu: Jadwal hari kerja per minggu (1-7, default 5 untuk Senin-Jumat).
        jumlah_hari_tidak_masuk: Jumlah hari cuti/izin tambahan dalam bulan tersebut (>= 0).
        potong_libur_nasional: Jika True, kurangkan Hari Libur Nasional SKB 3 Menteri pada hari
            kerja untuk tahun yang tersedia di katalog.

    Returns:
        Dictionary berisi status, bruto_dasar, dpp_50_persen, breakdown_lapisan,
        pph21_terutang, tarif_efektif_persen, take_home_pay_estimasi, periode_kalender,
        catatan_klasifikasi_subjek, catatan_kepatuhan, dasar_hukum, dan disclaimer.
    """
    try:
        cal_res = None
        use_daily = bool(is_tarif_per_hari)
        if int(periode_bulan or 0) > 0:
            target_year = (
                int(periode_tahun) if int(periode_tahun or 0) > 0 else get_today_wib().year
            )
            cal_res = resolve_working_days_in_month(
                target_year,
                int(periode_bulan),
                hari_kerja_per_minggu=int(hari_kerja_per_minggu),
                jumlah_hari_tidak_masuk=int(jumlah_hari_tidak_masuk),
                potong_libur_nasional=bool(potong_libur_nasional),
            )
            use_daily = True
        days_arg = cal_res.hari_kerja_efektif if cal_res is not None else (
            int(jumlah_hari_kerja) if use_daily else None
        )
        res = calculate_pph21_bukan_pegawai(
            penghasilan_bruto,
            biaya_pengurang_jasa=biaya_pengurang_jasa,
            is_jasa_katering=bool(is_jasa_katering),
            jumlah_hari_kerja=days_arg,
            is_tarif_per_hari=use_daily,
            periode_kalender=cal_res,
            sertakan_catatan_tidak_tetap=bool(use_daily and cal_res is not None),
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
