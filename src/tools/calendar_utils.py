"""Modul kalender hari kerja deterministik berbasis stdlib Python & katalog SKB 3 Menteri RI."""

from __future__ import annotations

import calendar
from datetime import date, datetime, timedelta, timezone

from src.schemas import WorkingDaysCalendarResult

WIB_TIMEZONE = timezone(timedelta(hours=7))

MIN_SUPPORTED_YEAR = 2024
MAX_SUPPORTED_YEAR = 2035

INDONESIAN_MONTH_NAMES: dict[int, str] = {
    1: "Januari",
    2: "Februari",
    3: "Maret",
    4: "April",
    5: "Mei",
    6: "Juni",
    7: "Juli",
    8: "Agustus",
    9: "September",
    10: "Oktober",
    11: "November",
    12: "Desember",
}

INDONESIAN_MONTH_ALIASES: dict[str, int] = {
    "januari": 1,
    "jan": 1,
    "februari": 2,
    "feb": 2,
    "pebruari": 2,
    "maret": 3,
    "mar": 3,
    "april": 4,
    "apr": 4,
    "mei": 5,
    "may": 5,
    "juni": 6,
    "jun": 6,
    "juli": 7,
    "jul": 7,
    "agustus": 8,
    "agu": 8,
    "ags": 8,
    "aug": 8,
    "september": 9,
    "sep": 9,
    "sept": 9,
    "oktober": 10,
    "okt": 10,
    "oct": 10,
    "november": 11,
    "nov": 11,
    "nopember": 11,
    "desember": 12,
    "des": 12,
    "dec": 12,
}

INDONESIAN_WEEKDAY_NAMES: dict[int, str] = {
    0: "Senin",
    1: "Selasa",
    2: "Rabu",
    3: "Kamis",
    4: "Jumat",
    5: "Sabtu",
    6: "Minggu",
}

INDONESIAN_WEEKDAY_ALIASES: dict[str, int] = {
    "senin": 0,
    "mon": 0,
    "monday": 0,
    "selasa": 1,
    "tue": 1,
    "tuesday": 1,
    "rabu": 2,
    "wed": 2,
    "wednesday": 2,
    "kamis": 3,
    "thu": 3,
    "thursday": 3,
    "jumat": 4,
    "jum'at": 4,
    "fri": 4,
    "friday": 4,
    "sabtu": 5,
    "sat": 5,
    "saturday": 5,
    "minggu": 6,
    "ahad": 6,
    "sun": 6,
    "sunday": 6,
}

# Katalog resmi Hari Libur Nasional Indonesia (SKB 3 Menteri: Menag, Menaker, MenPAN-RB).
# Sengaja hanya memuat Hari Libur Nasional (tanggal merah resmi), tidak termasuk Cuti Bersama
# karena Cuti Bersama bersifat fakultatif bagi pekerja swasta/lepas kecuali dinyatakan eksplisit.
INDONESIA_NATIONAL_HOLIDAYS: dict[int, dict[tuple[int, int], str]] = {
    2025: {
        (1, 1): "Tahun Baru 2025 Masehi",
        (1, 27): "Isra Mikraj Nabi Muhammad SAW",
        (1, 29): "Tahun Baru Imlek 2576 Kongzili",
        (3, 29): "Hari Suci Nyepi (Tahun Baru Saka 1947)",
        (3, 31): "Hari Raya Idulfitri 1446 Hijriah",
        (4, 1): "Hari Raya Idulfitri 1446 Hijriah",
        (4, 18): "Wafat Yesus Kristus",
        (4, 20): "Kebangkitan Yesus Kristus (Paskah)",
        (5, 1): "Hari Buruh Internasional",
        (5, 12): "Hari Raya Waisak 2569 BE",
        (5, 29): "Kenaikan Yesus Kristus",
        (6, 1): "Hari Lahir Pancasila",
        (6, 6): "Hari Raya Iduladha 1446 Hijriah",
        (6, 27): "1 Muharam Tahun Baru Islam 1447 Hijriah",
        (8, 17): "Proklamasi Kemerdekaan RI",
        (9, 5): "Maulid Nabi Muhammad SAW",
        (12, 25): "Kelahiran Yesus Kristus (Natal)",
    },
    2026: {
        (1, 1): "Tahun Baru 2026 Masehi",
        (1, 16): "Isra Mikraj Nabi Muhammad SAW",
        (2, 17): "Tahun Baru Imlek 2577 Kongzili",
        (3, 19): "Hari Suci Nyepi (Tahun Baru Saka 1948)",
        (3, 21): "Hari Raya Idulfitri 1447 Hijriah",
        (3, 22): "Hari Raya Idulfitri 1447 Hijriah",
        (4, 3): "Wafat Yesus Kristus",
        (4, 5): "Kebangkitan Yesus Kristus (Paskah)",
        (5, 1): "Hari Buruh Internasional",
        (5, 14): "Kenaikan Yesus Kristus",
        (5, 27): "Hari Raya Iduladha 1447 Hijriah",
        (5, 31): "Hari Raya Waisak 2570 BE",
        (6, 1): "Hari Lahir Pancasila",
        (6, 16): "Tahun Baru Islam 1448 Hijriah",
        (8, 17): "Proklamasi Kemerdekaan RI",
        (8, 25): "Maulid Nabi Muhammad SAW",
        (12, 25): "Hari Raya Natal",
    },
}


def get_today_wib(now_override: date | None = None) -> date:
    """Kembalikan tanggal kalender hari ini pada zona waktu WIB (UTC+7)."""
    if now_override is not None:
        return now_override
    return datetime.now(WIB_TIMEZONE).date()


def format_wib_reference_banner(now_override: date | None = None) -> str:
    """Susun 1 baris konteks tanggal WIB saat ini bagi router untuk memetakan rujukan relatif."""
    today = get_today_wib(now_override)
    nama_bulan = INDONESIAN_MONTH_NAMES[today.month]
    nama_hari = INDONESIAN_WEEKDAY_NAMES[today.weekday()]
    return (
        f"Referensi tanggal hari ini (WIB): {nama_hari}, {today.day} {nama_bulan} {today.year} "
        f"({today.isoformat()}). Gunakan hanya bila pengguna menyebut 'bulan ini'/'bulan depan'."
    )


def _resolve_weekly_off_days(
    hari_kerja_per_minggu: int,
    hari_libur_mingguan: list[str] | None,
) -> tuple[int, set[int]]:
    """Tentukan himpunan indeks hari libur mingguan (0=Senin..6=Minggu) secara deterministik."""
    if hari_libur_mingguan:
        parsed_off: set[int] = set()
        for raw_day in hari_libur_mingguan:
            key = str(raw_day).strip().lower()
            if key not in INDONESIAN_WEEKDAY_ALIASES:
                raise ValueError(
                    f"Nama hari libur mingguan tidak dikenali: '{raw_day}'. "
                    "Gunakan nama hari Indonesia (Senin s.d. Minggu)."
                )
            parsed_off.add(INDONESIAN_WEEKDAY_ALIASES[key])
        if len(parsed_off) >= 7:
            raise ValueError("Hari libur mingguan tidak boleh mencakup seluruh 7 hari seminggu.")
        effective_days_per_week = 7 - len(parsed_off)
        return effective_days_per_week, parsed_off

    if isinstance(hari_kerja_per_minggu, bool) or not isinstance(hari_kerja_per_minggu, int):
        raise ValueError("hari_kerja_per_minggu wajib berupa bilangan bulat antara 1 s.d. 7.")
    if not (1 <= hari_kerja_per_minggu <= 7):
        raise ValueError(
            f"hari_kerja_per_minggu harus antara 1 s.d. 7 (diterima: {hari_kerja_per_minggu})."
        )

    # Konvensi jadwal kerja Indonesia: 5 hr -> libur Sab-Min; 6 hr -> libur Min; 7 hr -> 0 libur
    if hari_kerja_per_minggu == 5:
        return 5, {5, 6}
    if hari_kerja_per_minggu == 6:
        return 6, {6}
    if hari_kerja_per_minggu == 7:
        return 7, set()

    # Untuk 1..4 hari kerja/minggu tanpa daftar libur eksplisit: hari kerja dimulai dari Senin
    off_days = set(range(hari_kerja_per_minggu, 7))
    return hari_kerja_per_minggu, off_days


def resolve_working_days_in_month(
    tahun: int,
    bulan: int,
    *,
    hari_kerja_per_minggu: int = 5,
    hari_libur_mingguan: list[str] | None = None,
    jumlah_hari_tidak_masuk: int = 0,
    potong_libur_nasional: bool = False,
) -> WorkingDaysCalendarResult:
    """Hitung jumlah hari kerja aktual pada bulan & tahun tertentu secara deterministik.

    Menggunakan `calendar.Calendar().itermonthdays2()` dari stdlib Python (0% tebakan LLM,
    otomatis akurat pada tahun kabisat) serta katalog resmi Hari Libur Nasional SKB 3 Menteri
    Indonesia (2025-2026) untuk catatan transparan maupun pengurangan eksplisit.

    Args:
        tahun: Tahun Masehi (2024 s.d. 2035).
        bulan: Bulan kalender (1 = Januari s.d. 12 = Desember).
        hari_kerja_per_minggu: Jumlah hari kerja per minggu (1..7, default 5 untuk Senin-Jumat).
        hari_libur_mingguan: Daftar nama hari libur mingguan opsional (mis. ['Sabtu', 'Minggu']).
        jumlah_hari_tidak_masuk: Jumlah hari cuti/izin/absen tambahan di luar libur mingguan (>= 0).
        potong_libur_nasional: Jika True dan katalog SKB tersedia, kurangkan hari libur nasional
            yang jatuh pada hari kerja (tidak dihitung ganda bila jatuh di akhir pekan).

    Returns:
        WorkingDaysCalendarResult berisi rincian hari kalender, akhir pekan, daftar libur nasional
        pada hari kerja, jumlah hari kerja efektif, dan catatan kalender transparan.

    Raises:
        ValueError: Jika parameter bulan, tahun, jadwal mingguan, atau hari tidak masuk tidak valid.
    """
    if isinstance(tahun, bool) or not isinstance(tahun, int):
        raise ValueError("tahun wajib berupa bilangan bulat (mis. 2026).")
    if not (MIN_SUPPORTED_YEAR <= tahun <= MAX_SUPPORTED_YEAR):
        raise ValueError(
            f"tahun harus berada pada rentang {MIN_SUPPORTED_YEAR}-{MAX_SUPPORTED_YEAR} "
            f"(diterima: {tahun})."
        )
    if isinstance(bulan, bool) or not isinstance(bulan, int) or not (1 <= bulan <= 12):
        raise ValueError(f"bulan harus antara 1 s.d. 12 (diterima: {bulan}).")
    if isinstance(jumlah_hari_tidak_masuk, bool) or not isinstance(jumlah_hari_tidak_masuk, int):
        raise ValueError("jumlah_hari_tidak_masuk wajib berupa bilangan bulat >= 0.")
    if jumlah_hari_tidak_masuk < 0:
        raise ValueError(
            f"jumlah_hari_tidak_masuk tidak boleh negatif (diterima: {jumlah_hari_tidak_masuk})."
        )

    effective_days_per_week, off_weekday_indices = _resolve_weekly_off_days(
        hari_kerja_per_minggu,
        hari_libur_mingguan,
    )

    cal = calendar.Calendar(firstweekday=0)
    month_days = [(day, wd) for day, wd in cal.itermonthdays2(tahun, bulan) if day != 0]
    total_days = len(month_days)

    off_counts: dict[str, int] = {
        INDONESIAN_WEEKDAY_NAMES[idx]: 0 for idx in sorted(off_weekday_indices)
    }
    scheduled_workdays: list[tuple[int, int]] = []
    for day, wd in month_days:
        if wd in off_weekday_indices:
            off_counts[INDONESIAN_WEEKDAY_NAMES[wd]] += 1
        else:
            scheduled_workdays.append((day, wd))

    katalog_tersedia = tahun in INDONESIA_NATIONAL_HOLIDAYS
    year_holidays = INDONESIA_NATIONAL_HOLIDAYS.get(tahun, {})
    weekday_holidays: list[dict[str, str]] = []
    for day, wd in scheduled_workdays:
        holiday_name = year_holidays.get((bulan, day))
        if holiday_name:
            weekday_holidays.append(
                {
                    "tanggal": f"{tahun:04d}-{bulan:02d}-{day:02d}",
                    "hari": INDONESIAN_WEEKDAY_NAMES[wd],
                    "keterangan": holiday_name,
                }
            )

    hari_kerja_sebelum_potong = len(scheduled_workdays)
    potongan_libur_nasional = (
        len(weekday_holidays) if (potong_libur_nasional and katalog_tersedia) else 0
    )
    hari_kerja_setelah_libur = hari_kerja_sebelum_potong - potongan_libur_nasional

    if jumlah_hari_tidak_masuk > hari_kerja_setelah_libur:
        raise ValueError(
            f"jumlah_hari_tidak_masuk ({jumlah_hari_tidak_masuk} hari) melebihi total hari kerja "
            f"tersedia pada {INDONESIAN_MONTH_NAMES[bulan]} {tahun} "
            f"({hari_kerja_setelah_libur} hari)."
        )

    hari_kerja_efektif = hari_kerja_setelah_libur - jumlah_hari_tidak_masuk
    nama_bulan = INDONESIAN_MONTH_NAMES[bulan]
    off_names = [INDONESIAN_WEEKDAY_NAMES[idx] for idx in sorted(off_weekday_indices)]

    if off_counts:
        off_desc = ", ".join(f"{cnt} {name}" for name, cnt in off_counts.items())
    else:
        off_desc = "tanpa hari libur mingguan"

    note_parts = [
        f"{nama_bulan} {tahun} memiliki {total_days} hari kalender ({off_desc}), "
        f"sehingga terdapat {hari_kerja_sebelum_potong} hari kerja terjadwal "
        f"({effective_days_per_week} hari kerja/minggu)."
    ]
    if potongan_libur_nasional > 0:
        tgl_list = ", ".join(f"{h['tanggal']} ({h['keterangan']})" for h in weekday_holidays)
        note_parts.append(
            f"Dikurangi {potongan_libur_nasional} Hari Libur Nasional SKB 3 Menteri yang jatuh "
            f"pada hari kerja: {tgl_list}."
        )
    elif katalog_tersedia and weekday_holidays:
        tgl_list = ", ".join(f"{h['tanggal']} ({h['keterangan']})" for h in weekday_holidays)
        alt_days = max(0, hari_kerja_efektif - len(weekday_holidays))
        note_parts.append(
            f"Catatan Tanggal Merah (SKB 3 Menteri {tahun}): terdapat {len(weekday_holidays)} "
            f"Hari Libur Nasional pada hari kerja ({tgl_list}) yang tidak otomatis dikurangkan "
            f"karena default menganggap hari kerja terjadwal tetap aktif. Jika Anda ikut libur "
            f"tanggal merah tersebut, hari kerja efektif menjadi {alt_days} hari — silakan minta "
            "'hitung ulang potong tanggal merah'."
        )
    elif katalog_tersedia:
        note_parts.append(
            f"Tidak terdapat Hari Libur Nasional (SKB 3 Menteri {tahun}) pada hari kerja di bulan "
            f"{nama_bulan} {tahun}."
        )
    else:
        note_parts.append(
            f"Katalog Hari Libur Nasional resmi SKB 3 Menteri untuk tahun {tahun} belum tersedia "
            "secara lokal; perhitungan memakai kalender hari kerja standar. Jika ada tanggal merah "
            "atau cuti, sebutkan jumlah harinya agar dihitung ulang."
        )

    if jumlah_hari_tidak_masuk > 0:
        note_parts.append(
            f"Dikurangi {jumlah_hari_tidak_masuk} hari tidak masuk/cuti tambahan → "
            f"total {hari_kerja_efektif} hari kerja efektif."
        )

    return WorkingDaysCalendarResult(
        tahun=tahun,
        bulan=bulan,
        nama_bulan=nama_bulan,
        total_hari_kalender=total_days,
        hari_kerja_per_minggu=effective_days_per_week,
        hari_libur_mingguan=off_names,
        rincian_akhir_pekan=off_counts,
        katalog_libur_tersedia=katalog_tersedia,
        hari_libur_nasional_pada_hari_kerja=weekday_holidays,
        potong_libur_nasional=bool(potong_libur_nasional and katalog_tersedia),
        jumlah_hari_tidak_masuk=jumlah_hari_tidak_masuk,
        hari_kerja_efektif=hari_kerja_efektif,
        catatan_kalender=" ".join(note_parts),
    )
