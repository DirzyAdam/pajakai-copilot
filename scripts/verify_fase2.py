"""Verifikasi Exit Gate Fase 2 (Prompts 7 bagian, Pydantic, Calculators, & Frankfurter Live)."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from src.prompts import AVAILABLE_PROMPTS, load_prompt  # noqa: E402
from src.schemas import ReflectionAudit, RouterDecision, TaxUserInput  # noqa: E402
from src.tools.calculators import (  # noqa: E402
    calculate_pph21_december_reconciliation,
    calculate_pph21_ter_monthly,
    evaluate_dtp_2026_eligibility,
)
from src.tools.fx_api import clear_fx_cache, convert_to_idr  # noqa: E402


def _print(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:4s}] {label}{suffix}")


def run_local_checks() -> bool:
    """Jalankan audit lokal Fase 2 (prompt 7 bagian, skema Pydantic, & 3 kalkulator)."""
    print("=== Audit Lokal Fase 2: PajakAI Copilot ===\n")
    ok = True

    # 1. Validasi 4 prompt modular 7 bagian
    for name in AVAILABLE_PROMPTS:
        try:
            text = load_prompt(name)
            _print("PASS", f"Prompt prompts/{name}.md", f"7 bagian lengkap ({len(text)} char)")
        except Exception as exc:
            _print("FAIL", f"Prompt prompts/{name}.md", str(exc))
            ok = False

    # 2. Validasi kontrak Pydantic & JSON schema
    try:
        TaxUserInput(message="  Simulasi PPh 21  ")
        RouterDecision.model_json_schema()
        ReflectionAudit.model_json_schema()
        _print(
            "PASS",
            "Kontrak Pydantic (src/schemas.py)",
            "Input, RouterDecision, ReflectionAudit",
        )
    except Exception as exc:
        _print("FAIL", "Kontrak Pydantic (src/schemas.py)", str(exc))
        ok = False

    # 3. Smoke test 3 kalkulator deterministik
    try:
        ter = calculate_pph21_ter_monthly(15_000_000, "K/1")
        dec = calculate_pph21_december_reconciliation(
            120_000_000, "TK/0", 2_200_000, iuran_pensiun_tahunan=2_400_000
        )
        dtp = evaluate_dtp_2026_eligibility(8_500_000, "TK/0", "13111")
        assert ter.pph21_bulanan == 900_000
        assert dec.pph21_desember == 680_000
        assert dtp.is_eligible_dtp is True and dtp.pph21_ditanggung_pemerintah == 127_500
        _print(
            "PASS",
            "Kalkulator Deterministik",
            f"TER=Rp {ter.pph21_bulanan:,} | Des=Rp {dec.pph21_desember:,} "
            f"| DTP=Rp {dtp.pph21_ditanggung_pemerintah:,}",
        )
    except Exception as exc:
        _print("FAIL", "Kalkulator Deterministik", str(exc))
        ok = False

    return ok


async def run_live_fx_checks() -> bool:
    """Jalankan audit live konversi USD/SGD dan TTL cache 6 jam ke Frankfurter API v1."""
    print("\n=== Audit Live Fase 2 (Frankfurter API v1) ===\n")
    clear_fx_cache()
    ok = True

    usd_1 = await convert_to_idr(1500, "USD")
    if usd_1.success and usd_1.amount_idr and usd_1.exchange_rate and not usd_1.from_cache:
        _print(
            "PASS",
            "Frankfurter Live USD->IDR",
            f"USD 1,500 * {usd_1.exchange_rate:,.2f} = Rp {usd_1.amount_idr:,} "
            f"(tgl {usd_1.rate_date})",
        )
        # Uji langsung integrasi FX -> Kalkulator TER (skenario ec-04)
        ter_fx = calculate_pph21_ter_monthly(usd_1.amount_idr, "K/0")
        _print(
            "PASS",
            "Integrasi FX -> TER (K/0)",
            f"Kategori {ter_fx.kategori_ter} ({ter_fx.tarif_ter_persen}%) "
            f"-> PPh 21 = Rp {ter_fx.pph21_bulanan:,}",
        )
    else:
        _print("FAIL", "Frankfurter Live USD->IDR", usd_1.error_message or "Gagal konversi")
        ok = False

    usd_2 = await convert_to_idr(2500, "USD")
    if usd_2.success and usd_2.from_cache:
        _print("PASS", "Frankfurter 6h TTL Cache", f"Cache hit USD 2,500 = Rp {usd_2.amount_idr:,}")
    else:
        _print("FAIL", "Frankfurter 6h TTL Cache", "Panggilan ke-2 tidak mengenai cache")
        ok = False

    sgd = await convert_to_idr(2000, "SGD")
    if sgd.success and sgd.amount_idr and sgd.exchange_rate:
        _print(
            "PASS",
            "Frankfurter Live SGD->IDR",
            f"SGD 2,000 * {sgd.exchange_rate:,.2f} = Rp {sgd.amount_idr:,} (tgl {sgd.rate_date})",
        )
    else:
        _print("FAIL", "Frankfurter Live SGD->IDR", sgd.error_message or "Gagal konversi")
        ok = False

    return ok


def main() -> int:
    """Entrypoint CLI verifikasi Exit Gate Fase 2 (lokal & live Frankfurter API)."""
    parser = argparse.ArgumentParser(description="Verifikasi Exit Gate Fase 2 PajakAI Copilot")
    parser.add_argument(
        "--check-live",
        action="store_true",
        help="Uji juga panggilan live ke Frankfurter API v1 (USD->IDR, SGD->IDR, cache hit)",
    )
    args = parser.parse_args()

    local_ok = run_local_checks()
    live_ok = asyncio.run(run_live_fx_checks()) if args.check_live else True

    print()
    if local_ok and live_ok:
        print("HASIL: SEMUA EXIT GATE FASE 2 LULUS.")
        return 0

    print("HASIL: ADA PEMERIKSAAN FASE 2 YANG GAGAL.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
