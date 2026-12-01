"""Unit test kalkulator PPh 21 deterministik, skema Pydantic, & 3 prompt 7 bagian."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from src.prompts import AVAILABLE_PROMPTS, REQUIRED_PROMPT_SECTIONS, load_prompt
from src.schemas import (
    ExtractedTaxParams,
    ReflectionAudit,
    RouterDecision,
    TaxUserInput,
)
from src.tools.calculators import (
    TaxValidationError,
    calculate_pph21_bukan_pegawai,
    calculate_pph21_december_reconciliation,
    calculate_pph21_pegawai_tidak_tetap_harian,
    calculate_pph21_ter_monthly,
    evaluate_dtp_2026_eligibility,
)
from src.tools.calendar_utils import resolve_working_days_in_month

GOLDEN_PATH = Path(__file__).resolve().parent.parent / "evals" / "golden_dataset.json"


class TestTERMonthlyCalculator:
    """Pengujian kalkulator PPh 21 bulanan TER (PP 58/2023) & validasi batas ekstrem."""

    @pytest.mark.parametrize(
        ("bruto", "ptkp", "thr", "exp_kat", "exp_rate", "exp_pph"),
        [
            (0, "TK/0", 0, "A", 0.0, 0),
            (5_400_000, "TK/0", 0, "A", 0.0, 0),
            (5_400_001, "TK/0", 0, "A", 0.25, 13_500),
            (6_000_000, "TK/0", 0, "A", 0.75, 45_000),
            (10_000_000, "K/0", 10_000_000, "A", 9.0, 1_800_000),
            (15_000_000, "K/1", 0, "B", 6.0, 900_000),
            (25_000_000, "K/2", 0, "B", 9.0, 2_250_000),
            (40_000_000, "K/3", 0, "C", 15.0, 6_000_000),
            (60_400_000, "K/3", 0, "C", 19.0, 11_476_000),
            (60_400_001, "K/3", 0, "C", 20.0, 12_080_000),
            (2_000_000_000, "K/3", 0, "C", 34.0, 680_000_000),
        ],
    )
    def test_ter_monthly_exact_amounts_and_boundaries(
        self,
        bruto: int,
        ptkp: str,
        thr: int,
        exp_kat: str,
        exp_rate: float,
        exp_pph: int,
    ) -> None:
        res = calculate_pph21_ter_monthly(bruto, ptkp, tunjangan_atau_thr=thr)
        assert res.kategori_ter == exp_kat
        assert res.tarif_ter_persen == exp_rate
        assert res.pph21_bulanan == exp_pph
        assert res.take_home_pay_estimasi == (bruto + thr) - exp_pph

    def test_ter_rejects_negative_income_and_invalid_ptkp(self) -> None:
        with pytest.raises(TaxValidationError):
            calculate_pph21_ter_monthly(-5_000_000, "TK/0")

        with pytest.raises(TaxValidationError):
            calculate_pph21_ter_monthly(10_000_000, "K/9")

        with pytest.raises(TaxValidationError):
            calculate_pph21_ter_monthly(10_000_000, "TK/0", tunjangan_atau_thr=-1)

    @pytest.mark.parametrize("bad_val", [float("nan"), float("inf"), float("-inf"), True])
    def test_ter_rejects_non_finite_and_bool_values(self, bad_val: object) -> None:
        with pytest.raises(TaxValidationError):
            calculate_pph21_ter_monthly(bad_val, "TK/0")  # type: ignore[arg-type]

    def test_ter_handles_unbounded_salary_above_999b(self) -> None:
        # Nominal di atas batas SQLite 999.999.999.999 tetap memakai lapisan terbuka 34%
        res = calculate_pph21_ter_monthly(2_000_000_000_000, "TK/0")
        assert res.tarif_ter_persen == 34.0
        assert res.pph21_bulanan == 680_000_000_000


class TestDecemberReconciliationCalculator:
    """Pengujian rekonsiliasi PPh 21 Desember (PMK 168/2023 & tarif Pasal 17 UU HPP)."""

    def test_kurang_bayar_and_cap_biaya_jabatan(self) -> None:
        res = calculate_pph21_december_reconciliation(
            bruto_tahunan=120_000_000,
            status_ptkp="TK/0",
            total_pph21_dipotong_jan_nov=2_200_000,
            iuran_pensiun_tahunan=2_400_000,
        )
        assert res.biaya_jabatan == 6_000_000
        assert res.penghasilan_neto_tahunan == 111_600_000
        assert res.pkp_tahunan == 57_600_000
        assert res.pph21_terutang_tahunan == 2_880_000
        assert res.pph21_desember == 680_000
        assert res.status_rekonsiliasi == "kurang_bayar"
        assert len(res.breakdown_lapisan) == 1

    def test_lebih_bayar_scenario(self) -> None:
        res = calculate_pph21_december_reconciliation(
            bruto_tahunan=78_000_000,
            status_ptkp="TK/0",
            total_pph21_dipotong_jan_nov=1_100_000,
        )
        assert res.biaya_jabatan == 3_900_000
        assert res.pkp_tahunan == 20_100_000
        assert res.pph21_terutang_tahunan == 1_005_000
        assert res.pph21_desember == -95_000
        assert res.status_rekonsiliasi == "lebih_bayar"

    def test_nihil_and_pkp_rounding_down_to_thousands(self) -> None:
        # Bruto 80.001.500 -> Biaya Jabatan 5% = 4.000.075 -> Neto 76.001.425
        # Neto - PTKP TK/0 (54.000.000) = 22.001.425 -> PKP dibulatkan ke bawah = 22.001.000
        # PPh setahun = 5% * 22.001.000 = 1.100.050
        res = calculate_pph21_december_reconciliation(
            bruto_tahunan=80_001_500,
            status_ptkp="TK/0",
            total_pph21_dipotong_jan_nov=1_100_050,
        )
        assert res.pkp_tahunan == 22_001_000
        assert res.pph21_terutang_tahunan == 1_100_050
        assert res.pph21_desember == 0
        assert res.status_rekonsiliasi == "nihil"

    def test_part_year_biaya_jabatan_cap(self) -> None:
        # Bekerja 6 bulan -> batas Biaya Jabatan = 6 * 500.000 = 3.000.000
        res = calculate_pph21_december_reconciliation(
            bruto_tahunan=100_000_000,
            status_ptkp="TK/0",
            total_pph21_dipotong_jan_nov=0,
            jumlah_bulan_bekerja=6,
        )
        assert res.biaya_jabatan == 3_000_000
        assert res.penghasilan_neto_tahunan == 97_000_000

    def test_all_five_pasal17_brackets_up_to_35_percent(self) -> None:
        # Bruto 6.078.000.000, TK/0 (54jt), Biaya Jabatan 6jt -> Neto 6.072jt -> PKP 6.018jt
        # L1: 60jt * 5% = 3jt
        # L2: 190jt * 15% = 28.5jt
        # L3: 250jt * 25% = 62.5jt
        # L4: 4500jt * 30% = 1350jt
        # L5: 1018jt * 35% = 356.3jt -> Total = 1.800.300.000
        res = calculate_pph21_december_reconciliation(
            bruto_tahunan=6_078_000_000,
            status_ptkp="TK/0",
            total_pph21_dipotong_jan_nov=1_500_000_000,
        )
        assert len(res.breakdown_lapisan) == 5
        assert res.breakdown_lapisan[-1].tarif_persen == 35.0
        assert res.pph21_terutang_tahunan == 1_800_300_000
        assert res.pph21_desember == 300_300_000


class TestDTP2026EligibilityCalculator:
    """Pengujian kelayakan insentif PPh 21 DTP 2026 (PMK 105/2025) & contoh Lampiran B."""

    def test_eligible_at_exact_10m_boundary(self) -> None:
        res = evaluate_dtp_2026_eligibility(10_000_000, "TK/0", "13111")
        assert res.klu_ditemukan is True
        assert res.is_klu_eligible is True
        assert res.is_salary_eligible is True
        assert res.is_eligible_dtp is True
        assert res.nama_sektor == "Tekstil dan Pakaian Jadi"
        assert res.pph21_ditanggung_pemerintah == 200_000
        assert res.pph21_dipotong_pegawai == 0
        assert res.take_home_pay_bersih == 10_000_000

    def test_ineligible_at_10m_plus_1_boundary(self) -> None:
        res = evaluate_dtp_2026_eligibility(10_000_001, "TK/0", "13111")
        assert res.is_klu_eligible is True
        assert res.is_salary_eligible is False
        assert res.is_eligible_dtp is False
        assert res.pph21_ditanggung_pemerintah == 0
        assert res.pph21_dipotong_pegawai == 200_000
        assert res.take_home_pay_bersih == 9_800_001

    def test_ineligible_unknown_klu_99999(self) -> None:
        res = evaluate_dtp_2026_eligibility(7_000_000, "TK/0", "99999")
        assert res.klu_ditemukan is False
        assert res.is_eligible_dtp is False
        assert res.nama_sektor is None
        assert res.pph21_dipotong_pegawai == 87_500

    def test_official_pmk_105_2025_lampiran_b_worked_examples(self) -> None:
        # Contoh 1 Lampiran B PMK 105/2025 (Tuan A, KLU 13111, TK/0, gaji Rp 8 jt)
        tuan_a = evaluate_dtp_2026_eligibility(8_000_000, "TK/0", "13111")
        assert tuan_a.is_eligible_dtp is True
        assert tuan_a.simulasi_ter.tarif_ter_persen == 1.5
        assert tuan_a.pph21_ditanggung_pemerintah == 120_000
        assert tuan_a.take_home_pay_bersih == 8_000_000

        tuan_a_des = calculate_pph21_december_reconciliation(
            bruto_tahunan=96_000_000,
            status_ptkp="TK/0",
            total_pph21_dipotong_jan_nov=1_320_000,
        )
        assert tuan_a_des.pph21_terutang_tahunan == 1_860_000
        assert tuan_a_des.pph21_desember == 540_000

        # Contoh 2 Lampiran B PMK 105/2025 (Tuan B, KLU 55110, K/1, tetap 10 jt + bonus 5 jt)
        tuan_b = evaluate_dtp_2026_eligibility(
            10_000_000, "K/1", "55110", penghasilan_tidak_teratur=5_000_000
        )
        assert tuan_b.is_eligible_dtp is True
        assert tuan_b.simulasi_ter.tarif_ter_persen == 6.0
        assert tuan_b.pph21_ditanggung_pemerintah == 900_000
        assert tuan_b.take_home_pay_bersih == 15_000_000

    def test_dtp_2026_non_permanent_and_bukan_pegawai_rules(self) -> None:
        # Contoh 4 Lampiran PMK 105/2025 (hlm. 43): KLU 31001, Rp 5 jt / 10 hari = Rp 500 rb/hr
        tuan_e = evaluate_dtp_2026_eligibility(
            5_000_000,
            None,
            "31001",
            subjek_pajak="pegawai_tidak_tetap",
            skema_pembayaran="mingguan_satuan_borongan",
            jumlah_hari_kerja=10,
            is_upah_per_hari=False,
        )
        assert tuan_e.is_eligible_dtp is True
        assert tuan_e.batas_maksimal_bruto_dtp == 500_000
        assert tuan_e.pph21_ditanggung_pemerintah_per_hari == 2_500
        assert tuan_e.pph21_ditanggung_pemerintah == 25_000
        assert tuan_e.pph21_dipotong_pegawai == 0
        assert tuan_e.take_home_pay_bersih == 5_000_000

        # Batas Rp 500.001/hari -> TIDAK LAYAK DTP 2026 (Pasal 4 ayat (3))
        over_daily = evaluate_dtp_2026_eligibility(
            500_001,
            None,
            "31001",
            subjek_pajak="pegawai_tidak_tetap",
            skema_pembayaran="harian",
        )
        assert over_daily.is_klu_eligible is True
        assert over_daily.is_salary_eligible is False
        assert over_daily.is_eligible_dtp is False
        assert over_daily.pph21_dipotong_pegawai == 2_500

        # Bukan Pegawai / Freelancer -> selalu TIDAK LAYAK (Pasal 4 ayat (1) PMK 105/2025)
        freelancer_dtp = evaluate_dtp_2026_eligibility(
            7_000_000,
            None,
            "13111",
            subjek_pajak="bukan_pegawai",
            skema_pembayaran="per_proyek_jasa",
        )
        assert freelancer_dtp.is_eligible_dtp is False
        assert freelancer_dtp.pph21_ditanggung_pemerintah == 0
        assert freelancer_dtp.pph21_dipotong_pegawai == 175_000
        assert freelancer_dtp.take_home_pay_bersih == 6_825_000


class TestNonPermanentDailyCalculator:
    """Pengujian kalkulator PPh 21 Pegawai Tidak Tetap (TER Harian & Pasal 17 > 2,5 jt)."""

    @pytest.mark.parametrize(
        ("bruto", "hari", "per_hari", "exp_skema", "exp_daily", "exp_total"),
        [
            (210_000, 1, True, "ter_harian_0", 0, 0),
            (450_000, 1, True, "ter_harian_0", 0, 0),
            (4_500_000, 10, False, "ter_harian_0", 0, 0),  # Lampiran IV.1.2 (Tuan L)
            (450_001, 1, True, "ter_harian_0_5", 2_250, 2_250),
            (500_000, 20, True, "ter_harian_0_5", 2_500, 50_000),  # Lampiran IV.1.1 (Tuan K)
            (2_500_000, 1, True, "ter_harian_0_5", 12_500, 12_500),
            (2_500_001, 1, True, "pasal17_50_persen_harian", 62_500, 62_500),
            (3_000_000, 1, True, "pasal17_50_persen_harian", 75_000, 75_000),  # Lampiran IV.1.3
            (15_000_000, 5, False, "pasal17_50_persen_harian", 75_000, 375_000),  # Lampiran IV.1.4
        ],
    )
    def test_daily_and_borongan_worked_examples(
        self,
        bruto: int,
        hari: int,
        per_hari: bool,
        exp_skema: str,
        exp_daily: int,
        exp_total: int,
    ) -> None:
        res = calculate_pph21_pegawai_tidak_tetap_harian(
            bruto, jumlah_hari_kerja=hari, is_upah_per_hari=per_hari
        )
        assert res.skema_tarif == exp_skema
        assert res.pph21_per_hari == exp_daily
        assert res.pph21_total == exp_total
        assert res.take_home_pay_total == res.total_bruto - exp_total

    def test_daily_validation_rejects_negative_and_zero_days(self) -> None:
        with pytest.raises(TaxValidationError):
            calculate_pph21_pegawai_tidak_tetap_harian(-100_000)
        with pytest.raises(TaxValidationError):
            calculate_pph21_pegawai_tidak_tetap_harian(500_000, jumlah_hari_kerja=0)


class TestNonEmployeeCalculator:
    """Pengujian kalkulator PPh 21 Bukan Pegawai / Freelancer (PMK 168/2023 Lampiran V)."""

    def test_official_pmk_168_2023_lampiran_v_worked_examples(self) -> None:
        # Contoh V.3 (Tuan T): perbaikan komputer Rp 7 jt -> DPP 3,5 jt -> 5% = Rp 175.000
        tuan_t = calculate_pph21_bukan_pegawai(7_000_000)
        assert tuan_t.dpp_50_persen == 3_500_000
        assert tuan_t.pph21_terutang == 175_000
        assert tuan_t.tarif_efektif_persen == 2.5
        assert tuan_t.take_home_pay_estimasi == 6_825_000

    def test_bukan_pegawai_daily_rate_with_calendar_and_subject_comparison_note(self) -> None:
        cal_nov = resolve_working_days_in_month(2026, 11, hari_kerja_per_minggu=5)
        res = calculate_pph21_bukan_pegawai(
            210_000,
            is_tarif_per_hari=True,
            periode_kalender=cal_nov,
            sertakan_catatan_tidak_tetap=True,
        )
        assert res.tarif_per_hari == 210_000
        assert res.jumlah_hari_kerja == 21
        assert res.penghasilan_bruto == 4_410_000
        assert res.dpp_50_persen == 2_205_000
        assert res.pph21_terutang == 110_250
        assert res.take_home_pay_estimasi == 4_299_750
        assert res.periode_kalender is not None
        assert res.periode_kalender.nama_bulan == "November"
        assert res.catatan_klasifikasi_subjek is not None
        assert "PEGAWAI TIDAK TETAP" in res.catatan_klasifikasi_subjek
        assert "Rp 0" in res.catatan_klasifikasi_subjek
        assert "Rp 4.410.000" in res.catatan_klasifikasi_subjek
        assert "Rp 110.250" in res.catatan_klasifikasi_subjek

        # Pegawai Tidak Tetap harian dengan kalender Mei 2026 (potong 3 libur nasional = 18 hari)
        cal_mei = resolve_working_days_in_month(
            2026, 5, hari_kerja_per_minggu=5, potong_libur_nasional=True
        )
        res_np = calculate_pph21_pegawai_tidak_tetap_harian(
            500_000,
            is_upah_per_hari=True,
            periode_kalender=cal_mei,
        )
        assert res_np.jumlah_hari_kerja == 18
        assert res_np.total_bruto == 9_000_000
        assert res_np.pph21_per_hari == 2_500
        assert res_np.pph21_total == 45_000
        assert res_np.take_home_pay_total == 8_955_000

        # Contoh V.1 (Tuan U): pengacara Rp 400 jt -> DPP 200 jt -> 3 jt + 21 jt = Rp 24.000.000
        tuan_u = calculate_pph21_bukan_pegawai(400_000_000)
        assert tuan_u.dpp_50_persen == 200_000_000
        assert len(tuan_u.breakdown_lapisan) == 2
        assert tuan_u.pph21_terutang == 24_000_000

        # Contoh V.4 (Tuan V): jasa AC Rp 10 jt minus biaya Rp 5,5 jt -> DPP 2,25 jt -> Rp 112.500
        tuan_v = calculate_pph21_bukan_pegawai(10_000_000, biaya_pengurang_jasa=5_500_000)
        assert tuan_v.bruto_dasar == 4_500_000
        assert tuan_v.dpp_50_persen == 2_250_000
        assert tuan_v.pph21_terutang == 112_500

        # Jasa katering: bruto penuh tanpa pengurang (Pasal 12 ayat (4) huruf a)
        katering = calculate_pph21_bukan_pegawai(
            10_000_000, biaya_pengurang_jasa=5_500_000, is_jasa_katering=True
        )
        assert katering.bruto_dasar == 10_000_000
        assert katering.pph21_terutang == 250_000

        # Kasus Rp 210.000 sebagai Bukan Pegawai -> 5% x 105.000 = Rp 5.250
        micro = calculate_pph21_bukan_pegawai(210_000)
        assert micro.pph21_terutang == 5_250

    def test_non_employee_rejects_excessive_deduction(self) -> None:
        with pytest.raises(TaxValidationError):
            calculate_pph21_bukan_pegawai(5_000_000, biaya_pengurang_jasa=6_000_000)


class TestGoldenDatasetExactSynchronization:
    """Verifikasi silang selisih Rp 0 antara 29 kasus numerik Golden Dataset dan kalkulator."""

    def test_all_numeric_golden_cases_match_calculators_zero_diff(self) -> None:
        cases = json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))
        checked = 0
        for case in cases:
            meta = case.get("metadata", {})
            ref = case["reference_outputs"]
            calc_type = meta.get("calc_type")

            if calc_type == "ter_monthly":
                res = calculate_pph21_ter_monthly(meta["bruto_bulanan"], meta["status_ptkp"])
                assert res.kategori_ter == ref["expected_kategori_ter"], case["id"]
                assert res.tarif_ter_persen == ref["expected_ter_rate"], case["id"]
                assert res.pph21_bulanan == ref["expected_pph21"], case["id"]
                checked += 1

            elif calc_type == "ter_daily":
                cal_d = (
                    resolve_working_days_in_month(
                        meta["periode_tahun"],
                        meta["periode_bulan"],
                        hari_kerja_per_minggu=meta.get("hari_kerja_per_minggu", 5),
                        jumlah_hari_tidak_masuk=meta.get("jumlah_hari_tidak_masuk", 0),
                        potong_libur_nasional=meta.get("potong_libur_nasional", False),
                    )
                    if meta.get("periode_bulan")
                    else None
                )
                res = calculate_pph21_pegawai_tidak_tetap_harian(
                    meta["penghasilan_bruto"],
                    jumlah_hari_kerja=meta.get("jumlah_hari_kerja", 1),
                    is_upah_per_hari=meta.get("is_upah_per_hari", True),
                    periode_kalender=cal_d,
                )
                assert res.pph21_total == ref["expected_pph21"], case["id"]
                if "expected_pph21_per_hari" in ref:
                    assert res.pph21_per_hari == ref["expected_pph21_per_hari"], case["id"]
                checked += 1

            elif calc_type == "bukan_pegawai":
                cal_bp = (
                    resolve_working_days_in_month(
                        meta["periode_tahun"],
                        meta["periode_bulan"],
                        hari_kerja_per_minggu=meta.get("hari_kerja_per_minggu", 5),
                        jumlah_hari_tidak_masuk=meta.get("jumlah_hari_tidak_masuk", 0),
                        potong_libur_nasional=meta.get("potong_libur_nasional", False),
                    )
                    if meta.get("periode_bulan")
                    else None
                )
                res = calculate_pph21_bukan_pegawai(
                    meta["penghasilan_bruto"],
                    biaya_pengurang_jasa=meta.get("biaya_pengurang_jasa", 0),
                    is_jasa_katering=meta.get("is_jasa_katering", False),
                    is_tarif_per_hari=meta.get("is_tarif_per_hari", cal_bp is not None),
                    periode_kalender=cal_bp,
                )
                assert res.pph21_terutang == ref["expected_pph21"], case["id"]
                checked += 1

            elif calc_type == "december_reconciliation":
                res = calculate_pph21_december_reconciliation(
                    bruto_tahunan=meta["bruto_tahunan"],
                    status_ptkp=meta["status_ptkp"],
                    total_pph21_dipotong_jan_nov=meta["pph_dipotong_jan_nov"],
                    iuran_pensiun_tahunan=meta["iuran_pensiun_tahunan"],
                )
                assert res.pkp_tahunan == ref["expected_pkp"], case["id"]
                assert res.pph21_terutang_tahunan == ref["expected_pph21_tahunan"], case["id"]
                assert res.pph21_desember == ref["expected_pph21"], case["id"]
                checked += 1

            elif calc_type == "dtp_2026":
                res = evaluate_dtp_2026_eligibility(
                    bruto_tetap_teratur=meta["bruto_bulanan"],
                    status_ptkp=meta["status_ptkp"],
                    kode_klu=meta["kode_klu"],
                )
                assert res.is_eligible_dtp == ref["expected_dtp_eligible"], case["id"]
                assert res.simulasi_ter is not None
                assert res.simulasi_ter.tarif_ter_persen == ref["expected_ter_rate"], case["id"]
                assert res.simulasi_ter.pph21_bulanan == ref["expected_pph21"], case["id"]
                checked += 1

            elif calc_type in ("dtp_2026_non_permanent", "dtp_2026_bukan_pegawai"):
                res = evaluate_dtp_2026_eligibility(
                    bruto_tetap_teratur=meta["penghasilan_bruto"],
                    status_ptkp=None,
                    kode_klu=meta["kode_klu"],
                    subjek_pajak=meta["subjek_pajak"],
                    skema_pembayaran=meta["skema_pembayaran"],
                    jumlah_hari_kerja=meta.get("jumlah_hari_kerja", 1),
                    is_upah_per_hari=meta.get("is_upah_per_hari", True),
                )
                assert res.is_eligible_dtp == ref["expected_dtp_eligible"], case["id"]
                actual_tax = (
                    res.pph21_ditanggung_pemerintah
                    if res.is_eligible_dtp
                    else res.pph21_dipotong_pegawai
                )
                assert actual_tax == ref["expected_pph21"], case["id"]
                checked += 1

        assert checked == 32


class TestSchemasAndModularPrompts:
    """Pengujian sanitasi input Pydantic, JSON Schema, & kelengkapan 7 bagian prompt."""

    def test_tax_user_input_validation_and_sanitization(self) -> None:
        clean = TaxUserInput(message="  Hitung   PPh 21 \x00\x07\n\t gaji  10 juta  ")
        assert clean.message == "Hitung PPh 21 gaji 10 juta"

        with pytest.raises(ValidationError):
            TaxUserInput(message="     ")

        with pytest.raises(ValidationError):
            TaxUserInput(message="\x00\x07")

        with pytest.raises(ValidationError):
            TaxUserInput(message="x" * 2001)

    def test_structured_output_json_schemas_build_cleanly(self) -> None:
        router_schema = RouterDecision.model_json_schema()
        audit_schema = ReflectionAudit.model_json_schema()
        assert "intent" in router_schema["properties"]
        assert "is_approved" in audit_schema["properties"]

        params = ExtractedTaxParams(
            gaji_bruto=15_000_000,
            status_ptkp=" k/1 ",
            kode_klu=" 13111 ",
            jumlah_bulan_bekerja=15,
        )
        assert params.status_ptkp == "K/1"
        assert params.kode_klu == "13111"
        assert params.jumlah_bulan_bekerja == 15

    @pytest.mark.parametrize("prompt_name", AVAILABLE_PROMPTS)
    def test_all_active_prompts_have_exact_seven_sections(self, prompt_name: str) -> None:
        text = load_prompt(prompt_name)
        for section in REQUIRED_PROMPT_SECTIONS:
            assert section in text, f"{prompt_name}.md missing {section}"
        # Anggaran ukuran prompt untuk menjaga efisiensi token & batas 8K TPM Groq fallback
        assert len(text) <= 5000, f"{prompt_name}.md terlalu panjang ({len(text)} char)"
