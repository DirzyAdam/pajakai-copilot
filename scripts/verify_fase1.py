"""Skrip verifikasi Exit Gate Fase 1 (CSV, SQLite, Golden Dataset math check, FAISS & LangSmith)."""

from __future__ import annotations

import argparse
import json
import math
import sys
from itertools import pairwise
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evals.seed_langsmith import DATASET_NAME, load_and_validate_golden_dataset  # noqa: E402
from src.config import get_settings  # noqa: E402
from src.rag.sql_engine import (  # noqa: E402
    execute_safe_sql,
    get_pasal17_brackets,
    lookup_klu_dtp,
    lookup_ptkp,
    lookup_ter_rate,
)


def _print(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:4s}] {label}{suffix}")


def _calc_pasal17_tax(pkp: int, brackets: list[dict]) -> int:
    remaining = pkp
    total_tax = 0.0
    prev_cap = 0
    for br in brackets:
        if remaining <= 0:
            break
        width = br["max_pkp"] - prev_cap
        taxable_in_band = min(remaining, width)
        total_tax += taxable_in_band * (br["tarif_persen"] / 100.0)
        remaining -= taxable_in_band
        prev_cap = br["max_pkp"]
    return math.floor(total_tax)


def verify_sqlite_and_csvs() -> bool:
    """Verifikasi keberadaan 4 CSV dan kelengkapan data pajak.db."""
    ok = True
    csv_files = [
        "data/seed_csv/ptkp_reference.csv",
        "data/seed_csv/ter_rates.csv",
        "data/seed_csv/pasal17_brackets.csv",
        "data/seed_csv/klu_dtp_2026.csv",
    ]
    missing = [p for p in csv_files if not (PROJECT_ROOT / p).is_file()]
    if missing:
        _print("FAIL", "CSV Seed Files", f"Hilang: {missing}")
        return False
    _print("PASS", "CSV Seed Files", "4 file CSV resmi tersedia")

    expected = {
        "ptkp_reference": 8,
        "ter_rates": 125,
        "pasal17_brackets": 5,
        "klu_dtp_2026": 133,
    }
    for table, exp_count in expected.items():
        res = execute_safe_sql(f"SELECT COUNT(*) AS n FROM {table}")
        actual = res["rows"][0]["n"]
        if actual == exp_count:
            _print("PASS", f"SQLite {table}", f"{actual} baris")
        else:
            _print("FAIL", f"SQLite {table}", f"Diharapkan {exp_count}, ditemukan {actual}")
            ok = False

    # Verifikasi kontinuitas 125 baris TER
    for kat, exp_len in (("A", 44), ("B", 40), ("C", 41)):
        res = execute_safe_sql(
            f"SELECT min_bruto, max_bruto, tarif_persen FROM ter_rates "
            f"WHERE kategori = '{kat}' ORDER BY min_bruto ASC"
        )
        rows = res["rows"]
        continuous = len(rows) == exp_len and rows[0]["min_bruto"] == 0
        if continuous:
            for prev, curr in pairwise(rows):
                bad_gap = curr["min_bruto"] != prev["max_bruto"] + 1
                bad_rate = curr["tarif_persen"] <= prev["tarif_persen"]
                if bad_gap or bad_rate:
                    continuous = False
                    break
        if continuous:
            _print("PASS", f"Kontinuitas TER Kategori {kat}", f"{len(rows)} lapisan tanpa celah")
        else:
            _print("FAIL", f"Kontinuitas TER Kategori {kat}", "Terdapat celah atau jumlah salah")
            ok = False

    return ok


def verify_golden_dataset_math() -> bool:
    """Verifikasi silang 100% ground truth numerik pada golden_dataset.json terhadap pajak.db."""
    cases = load_and_validate_golden_dataset()
    brackets = get_pasal17_brackets()
    mismatches: list[str] = []
    verified_numeric = 0

    for c in cases:
        meta = c.get("metadata", {})
        ref = c["reference_outputs"]
        calc_type = meta.get("calc_type")

        if calc_type == "ter_monthly":
            ptkp = lookup_ptkp(meta["status_ptkp"])
            ter = lookup_ter_rate(ptkp["kategori_ter"], meta["bruto_bulanan"])
            calc_pph = math.floor(meta["bruto_bulanan"] * ter["tarif_persen"] / 100.0)
            verified_numeric += 1
            if (
                ptkp["kategori_ter"] != ref["expected_kategori_ter"]
                or ter["tarif_persen"] != ref["expected_ter_rate"]
                or calc_pph != ref["expected_pph21"]
            ):
                mismatches.append(
                    f"{c['id']}: db=({ptkp['kategori_ter']},{ter['tarif_persen']}%,{calc_pph})"
                )

        elif calc_type == "december_reconciliation":
            ptkp = lookup_ptkp(meta["status_ptkp"])
            bruto = meta["bruto_tahunan"]
            biaya_jabatan = min(math.floor(0.05 * bruto), 6_000_000)
            neto = bruto - biaya_jabatan - meta["iuran_pensiun_tahunan"]
            pkp = max(0, ((neto - ptkp["nilai_ptkp_tahunan"]) // 1000) * 1000)
            pph_tahunan = _calc_pasal17_tax(pkp, brackets)
            pph_des = pph_tahunan - meta["pph_dipotong_jan_nov"]
            verified_numeric += 1
            if (
                pkp != ref["expected_pkp"]
                or pph_tahunan != ref["expected_pph21_tahunan"]
                or pph_des != ref["expected_pph21"]
            ):
                mismatches.append(
                    f"{c['id']}: db=(pkp={pkp},thn={pph_tahunan},des={pph_des}) != ref"
                )

        elif calc_type == "dtp_2026":
            ptkp = lookup_ptkp(meta["status_ptkp"])
            ter = lookup_ter_rate(ptkp["kategori_ter"], meta["bruto_bulanan"])
            klu = lookup_klu_dtp(meta["kode_klu"])
            eligible = bool(
                klu and klu["eligible_dtp"] == 1 and meta["bruto_bulanan"] <= 10_000_000
            )
            calc_pph = math.floor(meta["bruto_bulanan"] * ter["tarif_persen"] / 100.0)
            verified_numeric += 1
            if (
                eligible != ref["expected_dtp_eligible"]
                or ter["tarif_persen"] != ref["expected_ter_rate"]
                or calc_pph != ref["expected_pph21"]
            ):
                mismatches.append(
                    f"{c['id']}: db=(eligible={eligible},{ter['tarif_persen']}%,{calc_pph}) != ref"
                )

    if mismatches:
        _print("FAIL", "Validasi Ground Truth Golden Dataset", "; ".join(mismatches))
        return False

    ci_count = sum(1 for c in cases if c.get("metadata", {}).get("ci_subset"))
    _print(
        "PASS",
        "Golden Dataset Lokal",
        f"45 kasus valid (18/11/9/7), {verified_numeric} kasus numerik cocok 100% dgn pajak.db, "
        f"{ci_count} kasus CI subset",
    )
    return True


def verify_faiss_files() -> bool:
    """Verifikasi artefak indeks FAISS tersedia di data/faiss_index/."""
    settings = get_settings()
    idx_dir = PROJECT_ROOT / settings.faiss_index_path
    required = ["index.faiss", "index.pkl", "manifest.json"]
    missing = [f for f in required if not (idx_dir / f).is_file()]
    if missing:
        _print("FAIL", "Artefak FAISS", f"Hilang di {idx_dir}: {missing}")
        return False
    manifest = json.loads((idx_dir / "manifest.json").read_text(encoding="utf-8"))
    _print(
        "PASS",
        "Artefak FAISS",
        f"{manifest['total_chunks']} chunks dari {manifest['total_pages_indexed']} hlm "
        f"({manifest['chunks_per_regulasi']})",
    )
    return True


def verify_live_integrations() -> bool:
    """Uji live retrieval FAISS (Gemini Embedding) dan kelengkapan dataset LangSmith."""
    print("\n=== Audit Live Fase 1 (FAISS Retrieval & LangSmith Dataset) ===\n")
    ok = True

    from langsmith import Client

    from src.rag.vector_store import retrieve_legal_docs

    # 1. Uji Retrieval FAISS lintas 3 regulasi
    test_queries = [
        ("PP 58/2023", "pengelompokan kategori tarif efektif bulanan PTKP"),
        ("PMK 168/2023", "biaya jabatan iuran pensiun masa pajak terakhir Desember"),
        ("PMK 105/2025", "syarat penghasilan bruto sepuluh juta insentif PPh 21 DTP 2026"),
    ]
    for expected_reg, query in test_queries:
        try:
            docs = retrieve_legal_docs(query, k=3)
            regs_found = [d["regulasi"] for d in docs]
            if docs and expected_reg in regs_found:
                top = docs[0]
                _print("PASS", f"FAISS Retrieval ({expected_reg})", f"Top hit: {top['citation']}")
            else:
                _print(
                    "FAIL",
                    f"FAISS Retrieval ({expected_reg})",
                    f"Regulasi diharapkan tidak di top-3 (ditemukan: {regs_found})",
                )
                ok = False
        except Exception as exc:
            _print("FAIL", f"FAISS Retrieval ({expected_reg})", str(exc))
            ok = False

    # 2. Uji Dataset LangSmith pajakai-golden-v1
    try:
        settings = get_settings()
        api_key = settings.langsmith_api_key.get_secret_value()
        client = Client(api_key=api_key, api_url=settings.langsmith_endpoint)
        if not client.has_dataset(dataset_name=DATASET_NAME):
            _print("FAIL", f"LangSmith Dataset ({DATASET_NAME})", "Dataset belum ditemukan")
            ok = False
        else:
            dataset = client.read_dataset(dataset_name=DATASET_NAME)
            examples = list(client.list_examples(dataset_id=dataset.id))
            if len(examples) == 45:
                _print(
                    "PASS",
                    f"LangSmith Dataset ({DATASET_NAME})",
                    f"Tersimpan tepat {len(examples)} contoh (id={dataset.id})",
                )
            else:
                _print(
                    "FAIL",
                    f"LangSmith Dataset ({DATASET_NAME})",
                    f"Diharapkan 45 contoh, ditemukan {len(examples)}",
                )
                ok = False
    except Exception as exc:
        _print("FAIL", f"LangSmith Dataset ({DATASET_NAME})", str(exc))
        ok = False

    return ok


def main() -> int:
    """Entrypoint CLI verifikasi Exit Gate Fase 1 (CSV, SQLite, FAISS, & LangSmith)."""
    parser = argparse.ArgumentParser(description="Verifikasi Exit Gate Fase 1 PajakAI Copilot")
    parser.add_argument(
        "--check-live",
        action="store_true",
        help="Uji juga retrieval FAISS (Gemini Embedding) dan dataset LangSmith pajakai-golden-v1",
    )
    args = parser.parse_args()

    print("=== Audit Lokal Fase 1: PajakAI Copilot ===\n")
    ok_db = verify_sqlite_and_csvs()
    ok_gold = verify_golden_dataset_math()
    ok_faiss = verify_faiss_files()
    ok_live = verify_live_integrations() if args.check_live else True

    print()
    if ok_db and ok_gold and ok_faiss and ok_live:
        print("HASIL: SEMUA EXIT GATE FASE 1 LULUS.")
        return 0

    print("HASIL: ADA PEMERIKSAAN FASE 1 YANG GAGAL.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
