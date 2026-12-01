"""Unit test komprehensif untuk modul kalender hari kerja deterministik (calendar_utils.py)."""

from __future__ import annotations

from datetime import date

import pytest

from src.tools.calendar_utils import (
    INDONESIA_NATIONAL_HOLIDAYS,
    format_wib_reference_banner,
    get_today_wib,
    resolve_working_days_in_month,
)


class TestCalendarWorkingDays:
    """Pengujian perhitungan hari kerja bulanan, tahun kabisat, libur nasional, & validasi."""

    def test_november_2026_exact_working_days_by_schedule(self) -> None:
        # November 2026: 30 hari, 4 Sabtu (7,14,21,28), 5 Minggu (1,8,15,22,29), 0 libur nasional
        res_5 = resolve_working_days_in_month(2026, 11, hari_kerja_per_minggu=5)
        assert res_5.nama_bulan == "November"
        assert res_5.total_hari_kalender == 30
        assert res_5.rincian_akhir_pekan == {"Sabtu": 4, "Minggu": 5}
        assert res_5.hari_kerja_efektif == 21
        assert res_5.katalog_libur_tersedia is True
        assert res_5.hari_libur_nasional_pada_hari_kerja == []
        assert res_5.potong_libur_nasional is False

        # 6 hari kerja/minggu (Senin-Sabtu, libur Minggu saja) -> 30 - 5 = 25 hari
        res_6 = resolve_working_days_in_month(2026, 11, hari_kerja_per_minggu=6)
        assert res_6.rincian_akhir_pekan == {"Minggu": 5}
        assert res_6.hari_kerja_efektif == 25

        # 7 hari kerja/minggu -> 30 hari penuh
        res_7 = resolve_working_days_in_month(2026, 11, hari_kerja_per_minggu=7)
        assert res_7.rincian_akhir_pekan == {}
        assert res_7.hari_kerja_efektif == 30

        # Tidak masuk 2 hari -> 21 - 2 = 19 hari kerja efektif
        res_abs = resolve_working_days_in_month(
            2026, 11, hari_kerja_per_minggu=5, jumlah_hari_tidak_masuk=2
        )
        assert res_abs.hari_kerja_efektif == 19

    def test_february_leap_year_vs_common_year(self) -> None:
        # Februari 2026 (non-kabisat): 28 hari -> 20 hari kerja Senin-Jumat
        feb_2026 = resolve_working_days_in_month(2026, 2, hari_kerja_per_minggu=5)
        assert feb_2026.total_hari_kalender == 28
        assert feb_2026.hari_kerja_efektif == 20
        assert len(feb_2026.hari_libur_nasional_pada_hari_kerja) == 1  # 17 Feb Imlek (Selasa)

        # Februari 2028 (tahun kabisat): 29 hari -> 21 hari kerja Senin-Jumat
        feb_2028 = resolve_working_days_in_month(2028, 2, hari_kerja_per_minggu=5)
        assert feb_2028.total_hari_kalender == 29
        assert feb_2028.hari_kerja_efektif == 21
        assert feb_2028.katalog_libur_tersedia is False
        assert "belum tersedia" in feb_2028.catatan_kalender.lower()

    def test_may_2026_national_holidays_no_weekend_double_count(self) -> None:
        # Mei 2026: 31 hari, 5 Sabtu, 5 Minggu -> 21 hari kerja Senin-Jumat.
        # Tanggal merah SKB 3 Menteri Mei 2026:
        # - 1 Mei (Jumat): Hari Buruh Internasional -> di hari kerja
        # - 14 Mei (Kamis): Kenaikan Yesus Kristus -> di hari kerja
        # - 27 Mei (Rabu): Iduladha -> di hari kerja
        # - 31 Mei (Minggu): Waisak -> jatuh Minggu, TIDAK boleh dihitung ganda!
        default_mei = resolve_working_days_in_month(
            2026, 5, hari_kerja_per_minggu=5, potong_libur_nasional=False
        )
        assert default_mei.hari_kerja_efektif == 21
        assert len(default_mei.hari_libur_nasional_pada_hari_kerja) == 3
        assert "18 hari" in default_mei.catatan_kalender

        deduct_mei = resolve_working_days_in_month(
            2026, 5, hari_kerja_per_minggu=5, potong_libur_nasional=True
        )
        assert deduct_mei.potong_libur_nasional is True
        assert deduct_mei.hari_kerja_efektif == 18

        deduct_and_abs = resolve_working_days_in_month(
            2026,
            5,
            hari_kerja_per_minggu=5,
            jumlah_hari_tidak_masuk=1,
            potong_libur_nasional=True,
        )
        assert deduct_and_abs.hari_kerja_efektif == 17

    def test_custom_weekly_off_days_and_skb_catalog_coverage(self) -> None:
        # Libur kustom Jumat & Sabtu di November 2026: 4 Jumat + 4 Sabtu = 8 libur -> 22 hari
        custom = resolve_working_days_in_month(
            2026, 11, hari_libur_mingguan=["Jumat", "Sabtu"]
        )
        assert custom.hari_kerja_per_minggu == 5
        assert custom.hari_libur_mingguan == ["Jumat", "Sabtu"]
        assert custom.hari_kerja_efektif == 22

        assert len(INDONESIA_NATIONAL_HOLIDAYS[2025]) == 17
        assert len(INDONESIA_NATIONAL_HOLIDAYS[2026]) == 17

    def test_wib_reference_banner_and_validation_errors(self) -> None:
        fixed = date(2026, 11, 10)
        assert get_today_wib(fixed) == fixed
        banner = format_wib_reference_banner(fixed)
        assert "Selasa, 10 November 2026" in banner
        assert "2026-11-10" in banner

        with pytest.raises(ValueError, match="bulan"):
            resolve_working_days_in_month(2026, 13)
        with pytest.raises(ValueError, match="tahun"):
            resolve_working_days_in_month(2020, 11)
        with pytest.raises(ValueError, match="hari_kerja_per_minggu"):
            resolve_working_days_in_month(2026, 11, hari_kerja_per_minggu=8)
        with pytest.raises(ValueError, match="jumlah_hari_tidak_masuk"):
            resolve_working_days_in_month(2026, 11, jumlah_hari_tidak_masuk=-1)
        with pytest.raises(ValueError, match="melebihi"):
            resolve_working_days_in_month(2026, 11, jumlah_hari_tidak_masuk=25)
        with pytest.raises(ValueError, match="tidak dikenali"):
            resolve_working_days_in_month(2026, 11, hari_libur_mingguan=["Funday"])
