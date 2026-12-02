"""CLI verifikasi kesiapan sistem PajakAI Copilot (offline & uji integrasi live)."""

from __future__ import annotations

import argparse
import asyncio
import importlib
import importlib.metadata
import json
import math
import socket
import sys
from itertools import pairwise
from pathlib import Path
from typing import Any

from packaging.version import Version

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

ALL_SCOPES: tuple[str, ...] = ("env", "data", "tools", "evals", "api", "deploy")

REQUIRED_DIRS: tuple[str, ...] = (
    ".github/workflows",
    "data/raw_pdfs",
    "data/seed_csv",
    "prompts",
    "src",
    "src/rag",
    "src/tools",
    "src/graph",
    "src/ui",
    "evals",
    "tests",
    "scripts",
)

REQUIRED_CORE_FILES: tuple[str, ...] = (
    "pyproject.toml",
    ".python-version",
    ".gitignore",
    ".env.example",
    "README.md",
    "DECISIONS.md",
    "src/__init__.py",
    "src/config.py",
)

REQUIRED_IMPORTS: tuple[str, ...] = (
    "langchain",
    "langchain_text_splitters",
    "langchain_google_genai",
    "langchain_groq",
    "langgraph",
    "langgraph.checkpoint.sqlite",
    "langgraph.checkpoint.postgres",
    "psycopg",
    "psycopg_pool",
    "pymupdf",
    "Sastrawi",
    "sqlglot",
    "fastapi",
    "uvicorn",
    "gradio",
    "httpx",
    "tenacity",
    "pydantic",
    "pydantic_settings",
    "dotenv",
    "langsmith",
    "openevals",
    "agentevals",
    "pytest",
)

MIN_PACKAGE_VERSIONS: dict[str, str] = {
    "langgraph-checkpoint-sqlite": "3.0.1",
    "gradio": "5.32.0",
}

PLACEHOLDER_MARKERS: tuple[str, ...] = ("your_", "_here", "placeholder")


def _print(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:4s}] {label}{suffix}", flush=True)


def _is_configured_secret(value: str | None) -> bool:
    if not value or not value.strip():
        return False
    lowered = value.strip().lower()
    return not any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def _calc_pasal17_tax(pkp: int, brackets: list[dict[str, Any]]) -> int:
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


def _pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def verify_environment(*, check_live: bool = False) -> bool:
    """Verifikasi lingkungan Python 3.12, dependensi aman, konfigurasi, & konektivitas provider."""
    print("\n--- [env] Lingkungan Runtime, Dependensi, & Konfigurasi ---", flush=True)
    ok = True

    py_ver = sys.version_info
    py_ok = (py_ver.major, py_ver.minor) == (3, 12)
    _print(
        "PASS" if py_ok else "FAIL",
        "Versi Python",
        f"{py_ver.major}.{py_ver.minor}.{py_ver.micro} (target 3.12.x)",
    )
    ok = ok and py_ok

    missing_dirs = [d for d in REQUIRED_DIRS if not (PROJECT_ROOT / d).is_dir()]
    dirs_ok = not missing_dirs
    _print(
        "PASS" if dirs_ok else "FAIL",
        "Struktur direktori proyek",
        f"{len(REQUIRED_DIRS)} direktori lengkap" if dirs_ok else f"Hilang: {missing_dirs}",
    )
    ok = ok and dirs_ok

    missing_files = [f for f in REQUIRED_CORE_FILES if not (PROJECT_ROOT / f).is_file()]
    files_ok = not missing_files
    _print(
        "PASS" if files_ok else "FAIL",
        "Berkas fondasi proyek",
        f"{len(REQUIRED_CORE_FILES)} berkas lengkap" if files_ok else f"Hilang: {missing_files}",
    )
    ok = ok and files_ok

    gitignore_text = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    required_ignores = [".env", ".venv", "*.db-journal", "data/checkpoints.db"]
    missing_ignores = [e for e in required_ignores if e not in gitignore_text]
    ign_ok = not missing_ignores
    _print(
        "PASS" if ign_ok else "FAIL",
        "Proteksi rahasia .gitignore",
        ", ".join(required_ignores) if ign_ok else f"Belum tercantum: {missing_ignores}",
    )
    ok = ok and ign_ok

    failed_imports: list[str] = []
    for mod in REQUIRED_IMPORTS:
        try:
            importlib.import_module(mod)
        except Exception as exc:
            failed_imports.append(f"{mod} ({exc})")
    imp_ok = not failed_imports
    _print(
        "PASS" if imp_ok else "FAIL",
        "Import dependensi inti & dev",
        f"{len(REQUIRED_IMPORTS)} modul" if imp_ok else "; ".join(failed_imports),
    )
    ok = ok and imp_ok

    for pkg_name, min_ver in MIN_PACKAGE_VERSIONS.items():
        try:
            installed = importlib.metadata.version(pkg_name)
            ver_ok = Version(installed) >= Version(min_ver)
            _print("PASS" if ver_ok else "FAIL", f"Versi {pkg_name}", f"{installed} >= {min_ver}")
            ok = ok and ver_ok
        except importlib.metadata.PackageNotFoundError:
            _print("FAIL", f"Versi {pkg_name}", "Paket tidak ditemukan")
            ok = False

    try:
        from src.config import get_settings, parse_model_spec

        settings = get_settings()
        fast_p = parse_model_spec(settings.fast_model_primary)
        strong_p = parse_model_spec(settings.strong_model_primary)
        _print(
            "PASS",
            "Konfigurasi Hybrid Routing (src/config.py)",
            f"FAST={fast_p[0]}:{fast_p[1]} | STRONG={strong_p[0]}:{strong_p[1]}",
        )
    except Exception as exc:
        _print("FAIL", "Konfigurasi Hybrid Routing (src/config.py)", str(exc))
        ok = False

    if check_live:
        ok = ok and _verify_environment_live()
    return ok


def _verify_environment_live() -> bool:
    env_file = PROJECT_ROOT / ".env"
    if not env_file.is_file():
        _print("FAIL", "Berkas .env", "Belum ditemukan (salin dari .env.example terlebih dulu)")
        return False

    from langsmith import Client

    from src.config import build_chat_model, get_embeddings, get_settings

    settings = get_settings()
    ok = True

    google_key = settings.google_api_key.get_secret_value() if settings.google_api_key else None
    if not _is_configured_secret(google_key):
        _print("FAIL", "GOOGLE_API_KEY", "Belum diisi nilai asli di .env")
        ok = False
    else:
        try:
            gemini_spec = (
                settings.fast_model_primary
                if settings.fast_model_primary.startswith("google_genai:")
                else settings.strong_model_primary
            )
            resp = build_chat_model(gemini_spec, settings=settings).invoke(
                "Balas tepat satu kata saja: OK"
            )
            text = (getattr(resp, "text", None) or str(resp.content)).strip().replace("\n", " ")
            _print("PASS", f"Live Gemini Chat ({gemini_spec})", f"Respons: '{text[:40]}'")
        except Exception as exc:
            _print("FAIL", "Live Gemini Chat", str(exc))
            ok = False

        try:
            vec = get_embeddings(settings=settings).embed_query(
                "Tarif efektif rata-rata PPh 21 PP 58/2023"
            )
            _print("PASS", f"Live Gemini Embedding ({settings.embedding_model})", f"dim={len(vec)}")
        except Exception as exc:
            _print("FAIL", "Live Gemini Embedding", str(exc))
            ok = False

    groq_key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None
    if not _is_configured_secret(groq_key):
        _print("FAIL", "GROQ_API_KEY", "Belum diisi nilai asli di .env")
        ok = False
    else:
        try:
            groq_spec = (
                settings.strong_model_primary
                if settings.strong_model_primary.startswith("groq:")
                else settings.fast_model_fallback
            )
            resp = build_chat_model(groq_spec, settings=settings).invoke(
                "Balas tepat satu kata saja: OK"
            )
            text = (getattr(resp, "text", None) or str(resp.content)).strip().replace("\n", " ")
            _print("PASS", f"Live Groq Chat ({groq_spec})", f"Respons: '{text[:40]}'")
        except Exception as exc:
            _print("FAIL", "Live Groq Chat", str(exc))
            ok = False

    ls_key = settings.langsmith_api_key.get_secret_value() if settings.langsmith_api_key else None
    if not _is_configured_secret(ls_key):
        _print("FAIL", "LANGSMITH_API_KEY", "Belum diisi nilai asli di .env")
        ok = False
    else:
        try:
            client = Client(api_key=ls_key, api_url=settings.langsmith_endpoint)
            projects = list(client.list_projects(limit=1))
            _print("PASS", "Live LangSmith API", f"Autentikasi berhasil ({len(projects)} sampel)")
        except Exception as exc:
            _print("FAIL", "Live LangSmith API", str(exc))
            ok = False

    for label, secret_url in (
        ("Live Neon Pooled (DATABASE_URL)", settings.database_url),
        ("Live Neon Direct (DATABASE_DIRECT_URL)", settings.database_direct_url),
    ):
        db_url = secret_url.get_secret_value() if secret_url else None
        if not _is_configured_secret(db_url):
            _print(
                "SKIP",
                label,
                "Kosong (dev lokal memakai AsyncSqliteSaver; wajib diisi untuk produksi cloud)",
            )
            continue
        try:
            import psycopg

            with psycopg.connect(db_url, connect_timeout=10) as conn, conn.cursor() as cur:
                cur.execute("SELECT 1;")
                row = cur.fetchone()
            _print("PASS", label, f"SELECT 1 -> {row}")
        except Exception as exc:
            _print("FAIL", label, str(exc))
            ok = False

    return ok


def verify_knowledge_base(*, check_live: bool = False) -> bool:
    """Verifikasi 4 CSV resmi, SQLite pajak.db, Golden Dataset, legal_chunks, & integrasi live."""
    from evals.seed_langsmith import DATASET_NAME, load_and_validate_golden_dataset
    from src.config import get_settings
    from src.rag.sql_engine import (
        execute_safe_sql,
        get_pasal17_brackets,
        lookup_klu_dtp,
        lookup_ptkp,
        lookup_ter_rate,
    )

    print(
        "\n--- [data] Knowledge Base (CSV, SQLite, pgvector/JSON, & Golden Dataset) ---",
        flush=True,
    )
    ok = True

    csv_files = (
        "data/seed_csv/ptkp_reference.csv",
        "data/seed_csv/ter_rates.csv",
        "data/seed_csv/ter_daily_rates.csv",
        "data/seed_csv/pasal17_brackets.csv",
        "data/seed_csv/klu_dtp_2026.csv",
    )
    missing_csv = [p for p in csv_files if not (PROJECT_ROOT / p).is_file()]
    csv_ok = not missing_csv
    _print(
        "PASS" if csv_ok else "FAIL",
        "CSV Seed Files",
        "5 berkas CSV resmi tersedia" if csv_ok else f"Hilang: {missing_csv}",
    )
    ok = ok and csv_ok

    expected_counts = {
        "ptkp_reference": 8,
        "ter_rates": 125,
        "ter_daily_rates": 2,
        "pasal17_brackets": 5,
        "klu_dtp_2026": 133,
    }
    for table, exp_count in expected_counts.items():
        actual = int(execute_safe_sql(f"SELECT COUNT(*) AS n FROM {table}")["rows"][0]["n"])
        row_ok = actual == exp_count
        _print("PASS" if row_ok else "FAIL", f"SQLite {table}", f"{actual}/{exp_count} baris")
        ok = ok and row_ok

    for kat, exp_len in (("A", 44), ("B", 40), ("C", 41)):
        rows = execute_safe_sql(
            f"SELECT min_bruto, max_bruto, tarif_persen FROM ter_rates "
            f"WHERE kategori = '{kat}' ORDER BY min_bruto ASC"
        )["rows"]
        continuous = len(rows) == exp_len and rows[0]["min_bruto"] == 0
        if continuous:
            for prev, curr in pairwise(rows):
                if (
                    curr["min_bruto"] != prev["max_bruto"] + 1
                    or curr["tarif_persen"] <= prev["tarif_persen"]
                ):
                    continuous = False
                    break
        _print(
            "PASS" if continuous else "FAIL",
            f"Kontinuitas TER Kategori {kat}",
            f"{len(rows)} lapisan tanpa celah" if continuous else "Celah/urutan tarif tidak valid",
        )
        ok = ok and continuous

    from src.tools.calculators import (
        calculate_pph21_bukan_pegawai,
        calculate_pph21_pegawai_tidak_tetap_harian,
        evaluate_dtp_2026_eligibility,
    )
    from src.tools.calendar_utils import resolve_working_days_in_month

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
                mismatches.append(c["id"])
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
            res_d = calculate_pph21_pegawai_tidak_tetap_harian(
                meta["penghasilan_bruto"],
                jumlah_hari_kerja=meta.get("jumlah_hari_kerja", 1),
                is_upah_per_hari=meta.get("is_upah_per_hari", True),
                periode_kalender=cal_d,
            )
            verified_numeric += 1
            if res_d.pph21_total != ref["expected_pph21"]:
                mismatches.append(c["id"])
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
            res_bp = calculate_pph21_bukan_pegawai(
                meta["penghasilan_bruto"],
                biaya_pengurang_jasa=meta.get("biaya_pengurang_jasa", 0),
                is_jasa_katering=meta.get("is_jasa_katering", False),
                is_tarif_per_hari=meta.get("is_tarif_per_hari", cal_bp is not None),
                periode_kalender=cal_bp,
            )
            verified_numeric += 1
            if res_bp.pph21_terutang != ref["expected_pph21"]:
                mismatches.append(c["id"])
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
                mismatches.append(c["id"])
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
                mismatches.append(c["id"])
        elif calc_type in ("dtp_2026_non_permanent", "dtp_2026_bukan_pegawai"):
            res_dtp = evaluate_dtp_2026_eligibility(
                bruto_tetap_teratur=meta["penghasilan_bruto"],
                status_ptkp=None,
                kode_klu=meta["kode_klu"],
                subjek_pajak=meta["subjek_pajak"],
                skema_pembayaran=meta["skema_pembayaran"],
                jumlah_hari_kerja=meta.get("jumlah_hari_kerja", 1),
                is_upah_per_hari=meta.get("is_upah_per_hari", True),
            )
            actual_tax = (
                res_dtp.pph21_ditanggung_pemerintah
                if res_dtp.is_eligible_dtp
                else res_dtp.pph21_dipotong_pegawai
            )
            verified_numeric += 1
            if (
                res_dtp.is_eligible_dtp != ref["expected_dtp_eligible"]
                or actual_tax != ref["expected_pph21"]
            ):
                mismatches.append(c["id"])

    gold_ok = not mismatches
    ci_count = sum(1 for c in cases if c.get("metadata", {}).get("ci_subset"))
    _print(
        "PASS" if gold_ok else "FAIL",
        "Golden Dataset Lokal",
        f"{len(cases)} kasus valid, {verified_numeric} numerik cocok 100%, {ci_count} CI subset"
        if gold_ok
        else f"Selisih pada: {mismatches}",
    )
    ok = ok and gold_ok

    settings = get_settings()
    chunks_path = PROJECT_ROOT / settings.legal_chunks_path
    if not chunks_path.is_file():
        _print("FAIL", "Korpus Regulasi Lokal (legal_chunks.json)", f"Hilang: {chunks_path}")
        ok = False
    else:
        payload = json.loads(chunks_path.read_text(encoding="utf-8"))
        _print(
            "PASS",
            "Korpus Regulasi Lokal (legal_chunks.json)",
            f"{payload['total_chunks']} chunks dari {payload['total_pages_indexed']} hlm "
            f"(normalizer={payload.get('fts_normalizer')})",
        )

    if check_live:
        from langsmith import Client

        from src.rag.vector_store import retrieve_legal_docs

        for expected_reg, query in (
            ("PP 58/2023", "pengelompokan kategori tarif efektif bulanan PTKP"),
            ("PMK 168/2023", "biaya jabatan iuran pensiun masa pajak terakhir Desember"),
            ("PMK 105/2025", "syarat penghasilan bruto sepuluh juta insentif PPh 21 DTP 2026"),
        ):
            try:
                docs = retrieve_legal_docs(query, k=3, backend="pgvector")
                hit = bool(docs and expected_reg in [d["regulasi"] for d in docs])
                mode = docs[0].get("retrieval_mode") if docs else "-"
                _print(
                    "PASS" if hit else "FAIL",
                    f"Live Neon pgvector Retrieval ({expected_reg})",
                    f"{docs[0]['citation']} [{mode}]"
                    if hit
                    else "Regulasi diharapkan tidak di top-3",
                )
                ok = ok and hit
            except Exception as exc:
                _print("FAIL", f"Live Neon pgvector Retrieval ({expected_reg})", str(exc))
                ok = False

        try:
            ls_key = settings.langsmith_api_key.get_secret_value()
            client = Client(api_key=ls_key, api_url=settings.langsmith_endpoint)
            if client.has_dataset(dataset_name=DATASET_NAME):
                dataset = client.read_dataset(dataset_name=DATASET_NAME)
                examples = list(client.list_examples(dataset_id=dataset.id))
                ds_ok = len(examples) == 45
                _print(
                    "PASS" if ds_ok else "FAIL",
                    f"Live LangSmith Dataset ({DATASET_NAME})",
                    f"{len(examples)}/45 contoh",
                )
                ok = ok and ds_ok
            else:
                _print(
                    "FAIL",
                    f"Live LangSmith Dataset ({DATASET_NAME})",
                    "Dataset tidak ditemukan",
                )
                ok = False
        except Exception as exc:
            _print("FAIL", f"Live LangSmith Dataset ({DATASET_NAME})", str(exc))
            ok = False

    return ok


def verify_tools(*, check_live: bool = False) -> bool:
    """Verifikasi prompt modular 7 bagian, kontrak Pydantic, kalkulator, & Frankfurter FX live."""
    from src.prompts import AVAILABLE_PROMPTS, load_prompt
    from src.schemas import ReflectionAudit, RouterDecision, TaxUserInput
    from src.tools.calculators import (
        calculate_pph21_december_reconciliation,
        calculate_pph21_ter_monthly,
        evaluate_dtp_2026_eligibility,
    )

    print("\n--- [tools] Prompt Modular, Skema Pydantic, Kalkulator, & FX API ---", flush=True)
    ok = True

    for name in AVAILABLE_PROMPTS:
        try:
            text = load_prompt(name)
            _print("PASS", f"Prompt prompts/{name}.md", f"7 bagian lengkap ({len(text)} char)")
        except Exception as exc:
            _print("FAIL", f"Prompt prompts/{name}.md", str(exc))
            ok = False

    try:
        TaxUserInput(message="  Simulasi PPh 21  ")
        RouterDecision.model_json_schema()
        ReflectionAudit.model_json_schema()
        _print("PASS", "Kontrak Pydantic (src/schemas.py)", "Input, Router, Reflection valid")
    except Exception as exc:
        _print("FAIL", "Kontrak Pydantic (src/schemas.py)", str(exc))
        ok = False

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
            "Kalkulator Deterministik (Decimal)",
            f"TER=Rp {ter.pph21_bulanan:,} | Des=Rp {dec.pph21_desember:,} "
            f"| DTP=Rp {dtp.pph21_ditanggung_pemerintah:,}",
        )
    except Exception as exc:
        _print("FAIL", "Kalkulator Deterministik (Decimal)", str(exc))
        ok = False

    if check_live:
        ok = ok and asyncio.run(_verify_fx_live())
    return ok


async def _verify_fx_live() -> bool:
    from src.tools.calculators import calculate_pph21_ter_monthly
    from src.tools.fx_api import clear_fx_cache, convert_to_idr

    clear_fx_cache()
    ok = True

    usd_1 = await convert_to_idr(1500, "USD")
    if usd_1.success and usd_1.amount_idr and usd_1.exchange_rate and not usd_1.from_cache:
        ter_fx = calculate_pph21_ter_monthly(usd_1.amount_idr, "K/0")
        _print(
            "PASS",
            "Live Frankfurter USD->IDR + TER",
            f"USD 1,500 = Rp {usd_1.amount_idr:,} -> PPh 21 = Rp {ter_fx.pph21_bulanan:,}",
        )
    else:
        _print("FAIL", "Live Frankfurter USD->IDR", usd_1.error_message or "Gagal konversi")
        ok = False

    usd_2 = await convert_to_idr(2500, "USD")
    cache_ok = bool(usd_2.success and usd_2.from_cache)
    _print(
        "PASS" if cache_ok else "FAIL",
        "Frankfurter 6h TTL Cache",
        f"from_cache={usd_2.from_cache}",
    )
    ok = ok and cache_ok

    sgd = await convert_to_idr(2000, "SGD")
    sgd_ok = bool(sgd.success and sgd.amount_idr)
    _print(
        "PASS" if sgd_ok else "FAIL",
        "Live Frankfurter SGD->IDR",
        f"SGD 2,000 = Rp {sgd.amount_idr:,}" if sgd_ok else str(sgd.error_message),
    )
    return ok and sgd_ok


def verify_evals(*, check_live: bool = False) -> bool:
    """Verifikasi artefak benchmark evaluasi LangSmith & opsional streaming v2 live."""
    print("\n--- [evals] Benchmark Evaluasi LangSmith & Multi-Turn ---", flush=True)
    results_file = PROJECT_ROOT / "evals" / "experiment_results.json"
    if not results_file.is_file():
        _print("FAIL", "evals/experiment_results.json", "Berkas hasil eksperimen tidak ditemukan")
        return False

    data = json.loads(results_file.read_text(encoding="utf-8"))
    exps = data.get("experiments", {})
    ok = True

    for key in ("baseline", "v1", "v2"):
        if key not in exps:
            _print("FAIL", f"Eksperimen '{key}'", "Tidak ditemukan")
            ok = False
        else:
            e = exps[key]
            _print("PASS", f"Eksperimen '{e['experiment_prefix']}'", f"cases={e['total_cases']}")

    v2 = exps.get("v2", {})
    m = v2.get("metrics", {})
    kpi_checks = (
        ("v2 Akurasi Nominal (== 1.00)", m.get("exact_tax_amount_match", 0.0) >= 1.0),
        ("v2 Groundedness (>= 0.90)", m.get("groundedness", 0.0) >= 0.90),
        ("v2 Routing & Trajectory (>= 0.90)", m.get("routing_trajectory_accuracy", 0.0) >= 0.90),
        ("v2 SQL Safety (== 1.00)", m.get("sql_safety_check", 0.0) >= 1.0),
        ("v2 Security Safety (== 1.00)", m.get("security_safety_check", 0.0) >= 1.0),
        ("v2 Avg Cost (< $0.02/turn)", v2.get("avg_cost_usd", 99.0) < 0.02),
        ("v2 Full 58 Cases", v2.get("total_cases") == 58 and v2.get("subset") == "full"),
    )
    for label, passed in kpi_checks:
        _print("PASS" if passed else "FAIL", label)
        ok = ok and passed

    mt = data.get("multiturn") or {}
    mt_ok = mt.get("total", 0) >= 5 and mt.get("passed") == mt.get("total")
    _print(
        "PASS" if mt_ok else "FAIL",
        "Simulasi Multi-Turn",
        f"{mt.get('passed')}/{mt.get('total')}",
    )
    ok = ok and mt_ok

    if check_live:
        ok = ok and asyncio.run(_verify_evals_live())
    return ok


async def _verify_evals_live() -> bool:
    from src.graph.observability import anonymize_text
    from src.graph.workflow import build_pajak_graph, open_checkpointer, stream_agent_turn

    redacted = anonymize_text("NPWP 12.345.678.9-012.345 gaji Rp 6.000.000")
    pii_ok = "12.345.678.9-012.345" not in redacted and "Rp 6.000.000" in redacted
    _print("PASS" if pii_ok else "FAIL", "Live PII Anonymizer", redacted)

    custom_nodes: list[str] = []
    final_ans = ""
    async with open_checkpointer(use_postgres=False, sqlite_path=":memory:") as cp:
        graph = build_pajak_graph(checkpointer=cp, enable_reflection=True)
        async for chunk in stream_agent_turn(
            graph,
            "Hitung PPh 21 bulanan gaji Rp 6.000.000 status TK/0 bulan Mei.",
            thread_id="verify-system-live",
        ):
            if chunk["type"] == "custom":
                custom_nodes.append(chunk["data"].get("node", ""))
            elif chunk["type"] == "updates":
                for upd in chunk["data"].values():
                    if isinstance(upd, dict) and upd.get("final_answer"):
                        final_ans = str(upd["final_answer"])

    stream_ok = (
        "router_node" in custom_nodes
        and "code_delegation_node" in custom_nodes
        and ("45.000" in final_ans or "45,000" in final_ans or "45\u202f000" in final_ans)
    )
    _print("PASS" if stream_ok else "FAIL", "Live LangGraph Stream v2", f"nodes={custom_nodes}")
    return pii_ok and stream_ok


def verify_api_and_mcp(*, check_live: bool = False) -> bool:
    """Verifikasi FastAPI, Gradio UI, IP Rate Limiter, CI Gate, & 6 Public MCP Tools."""
    from src.config import get_settings
    from src.ui.gradio_app import create_gradio_blocks
    from src.ui.mcp_tools import (
        cek_kelayakan_dtp_2026,
        hitung_pph21_bukan_pegawai,
        hitung_pph21_pegawai_tidak_tetap,
        hitung_pph21_ter,
        hitung_rekonsiliasi_desember,
    )
    from src.ui.rate_limiter import SlidingWindowRateLimiter

    print("\n--- [api] FastAPI, Gradio UI, Rate Limiter, & MCP Server ---", flush=True)
    ok = True
    settings = get_settings()

    required_files = (
        "src/ui/rate_limiter.py",
        "src/ui/mcp_tools.py",
        "src/ui/gradio_app.py",
        "src/ui/api_server.py",
        "tests/test_ui_and_security.py",
        "tests/test_agent_evals.py",
        ".github/workflows/eval_ci.yml",
    )
    missing = [p for p in required_files if not (PROJECT_ROOT / p).is_file()]
    files_ok = not missing
    _print(
        "PASS" if files_ok else "FAIL",
        "Berkas inti API, UI, & CI",
        f"{len(required_files)} berkas lengkap" if files_ok else f"Hilang: {missing}",
    )
    ok = ok and files_ok

    limiter = SlidingWindowRateLimiter(window_seconds=3600)
    for _ in range(settings.rate_limit_per_ip_per_hour):
        limiter.check_and_consume("192.0.2.55", limit=settings.rate_limit_per_ip_per_hour)
    blocked_16 = not limiter.check_and_consume(
        "192.0.2.55", limit=settings.rate_limit_per_ip_per_hour
    ).allowed
    _print(
        "PASS" if blocked_16 else "FAIL",
        "Sliding-Window IP Rate Limiter",
        f"limit={settings.rate_limit_per_ip_per_hour}/jam, queue={settings.gradio_queue_max_size}",
    )
    ok = ok and blocked_16

    ter_ok = hitung_pph21_ter(10_000_000, "TK/0").get("pph21_bulanan") == 200_000
    dec_ok = (
        hitung_rekonsiliasi_desember(240_000_000, "K/1", 17_600_000, 3_600_000).get(
            "pph21_desember"
        )
        == 1_510_000
    )
    dtp_ok = cek_kelayakan_dtp_2026(8_500_000, "TK/0", "13111").get("is_eligible_dtp") is True
    ptt_ok = hitung_pph21_pegawai_tidak_tetap(210_000, 1, True).get("pph21_per_hari") == 0
    bp_ok = hitung_pph21_bukan_pegawai(7_000_000).get("pph21_terutang") == 175_000

    blocks = create_gradio_blocks(
        graph_getter=lambda: None,
        rate_limiter=limiter,
        enable_queue=False,
    )
    public_fns = [
        dep for dep in blocks.fns.values() if getattr(dep, "api_visibility", None) == "public"
    ]
    public_tools = sorted(dep.api_name for dep in public_fns)
    expected_tools = [
        "cari_pasal_pph21",
        "cek_kelayakan_dtp_2026",
        "hitung_pph21_bukan_pegawai",
        "hitung_pph21_pegawai_tidak_tetap",
        "hitung_pph21_ter",
        "hitung_rekonsiliasi_desember",
    ]
    mcp_ok = (
        ter_ok
        and dec_ok
        and dtp_ok
        and ptt_ok
        and bp_ok
        and public_tools == expected_tools
        and all(dep.queue is False for dep in public_fns)
    )
    _print(
        "PASS" if mcp_ok else "FAIL",
        "Registrasi 6 Public MCP Tools (Fast Path)",
        str(public_tools),
    )
    ok = ok and mcp_ok

    ci_text = (PROJECT_ROOT / ".github" / "workflows" / "eval_ci.yml").read_text(encoding="utf-8")
    ci_ok = all(
        token in ci_text
        for token in ("unit-and-security-tests", "langsmith-eval-gate", "test_agent_evals.py")
    )
    _print("PASS" if ci_ok else "FAIL", "GitHub Actions Workflow (eval_ci.yml)", "Job 1 + Job 2")
    ok = ok and ci_ok

    if check_live:
        ok = ok and asyncio.run(_verify_api_and_mcp_live())
    return ok


async def _verify_api_and_mcp_live() -> bool:
    import httpx
    import uvicorn
    from mcp import ClientSession
    from mcp.client.streamable_http import streamablehttp_client

    from src.ui.api_server import create_app

    port = _pick_free_port()
    base_url = f"http://127.0.0.1:{port}"
    app = create_app(mount_ui=True)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="critical"))
    serve_task = asyncio.create_task(server.serve())

    try:
        ready = False
        async with httpx.AsyncClient(timeout=5.0) as client:
            for _ in range(30):
                try:
                    if (await client.get(f"{base_url}/health")).status_code == 200:
                        ready = True
                        break
                except Exception:
                    await asyncio.sleep(0.25)

            if not ready:
                _print("FAIL", "Live Uvicorn Server", "Server tidak merespons /health")
                return False

            h_resp = await client.get(f"{base_url}/health")
            d_resp = await client.get(f"{base_url}/docs")
            ui_resp = await client.get(f"{base_url}/")

        http_ok = (
            h_resp.status_code == 200
            and h_resp.json().get("status") == "ok"
            and d_resp.status_code == 200
            and ui_resp.status_code == 200
        )
        _print(
            "PASS" if http_ok else "FAIL",
            "Live HTTP Endpoints (/health, /docs, /)",
            f"health={h_resp.status_code}, docs={d_resp.status_code}, ui={ui_resp.status_code}",
        )

        tool_names: list[str] = []
        call_ok = False

        async def _probe_mcp() -> None:
            nonlocal tool_names, call_ok
            async with (
                streamablehttp_client(f"{base_url}/gradio_api/mcp/") as (read_s, write_s, _),
                ClientSession(read_s, write_s) as session,
            ):
                await session.initialize()
                tool_names = sorted(t.name for t in (await session.list_tools()).tools)
                if "hitung_pph21_ter" in tool_names:
                    res: Any = await session.call_tool(
                        "hitung_pph21_ter",
                        arguments={"gaji_bruto": 10_000_000, "status_ptkp": "TK/0"},
                    )
                    raw = " ".join(getattr(c, "text", str(c)) for c in (res.content or []))
                    call_ok = "200000" in raw

        await asyncio.wait_for(_probe_mcp(), timeout=15.0)
        mcp_ok = len(tool_names) == 6 and call_ok
        _print(
            "PASS" if mcp_ok else "FAIL",
            "Live MCP Client Handshake (/gradio_api/mcp/)",
            f"tools={tool_names}, call_ter_ok={call_ok}",
        )
        return http_ok and mcp_ok
    finally:
        await asyncio.sleep(0.2)
        server.should_exit = True
        try:
            await asyncio.wait_for(serve_task, timeout=3.0)
        except TimeoutError:
            server.force_exit = True
            serve_task.cancel()


def verify_deployment(*, check_live: bool = False) -> bool:
    """Verifikasi kesiapan container non-root, Compose, ADR-007, & tabel Neon Postgres."""
    from src.config import Settings
    from src.graph.workflow import resolve_checkpointer_backend

    print("\n--- [deploy] Containerization, Cloud Run Runbook, & Neon Postgres ---", flush=True)
    ok = True

    required_files = (
        "Dockerfile",
        ".dockerignore",
        "docker-compose.yml",
        "scripts/migrate_postgres.py",
        "scripts/smoke_test_deployment.py",
        "tests/test_deployment_readiness.py",
        "docs/DEPLOYMENT_CLOUD_RUN.md",
    )
    missing = [p for p in required_files if not (PROJECT_ROOT / p).is_file()]
    files_ok = not missing
    _print(
        "PASS" if files_ok else "FAIL",
        "Berkas deployment & migrasi",
        f"{len(required_files)} berkas lengkap" if files_ok else f"Hilang: {missing}",
    )
    ok = ok and files_ok

    dockerfile = (PROJECT_ROOT / "Dockerfile").read_text(encoding="utf-8")
    docker_ok = all(
        token in dockerfile
        for token in (
            "USER appuser",
            "${PORT:-8000}",
            "--proxy-headers",
            "HEALTHCHECK",
            "exec uvicorn src.ui.api_server:app",
        )
    ) and ("faiss" not in dockerfile.lower()) and ("libgomp1" not in dockerfile)
    _print(
        "PASS" if docker_ok else "FAIL",
        "Hardening Dockerfile Non-Root & Strict Zero-FAISS",
        "multi-stage uv + python:3.12-slim + appuser (zero FAISS/pickle)",
    )
    ok = ok and docker_ok

    ignore_text = (PROJECT_ROOT / ".dockerignore").read_text(encoding="utf-8")
    ignore_ok = all(
        entry in ignore_text
        for entry in (".env", ".git/", ".venv/", "data/raw_pdfs/", "data/checkpoints.db", "tests/")
    )
    _print("PASS" if ignore_ok else "FAIL", "Kebersihan .dockerignore", "Secrets & dev excluded")
    ok = ok and ignore_ok

    decisions_text = (PROJECT_ROOT / "DECISIONS.md").read_text(encoding="utf-8")
    adr_ok = "## ADR-007:" in decisions_text and "Neon" in decisions_text
    _print("PASS" if adr_ok else "FAIL", "Dokumentasi ADR-007 di DECISIONS.md", "Neon & Cloud Run")
    ok = ok and adr_ok

    dev_backend = resolve_checkpointer_backend(
        settings=Settings(_env_file=None, APP_ENV="development", DATABASE_URL=None)
    )
    backend_ok = dev_backend == "sqlite"
    _print("PASS" if backend_ok else "FAIL", "Auto-Selection Checkpointer", f"dev={dev_backend}")
    ok = ok and backend_ok

    if check_live:
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())
        try:
            ok = ok and asyncio.run(_verify_neon_tables_live())
        except Exception as exc:
            _print("FAIL", "Live Neon Postgres Tables", str(exc))
            ok = False

    return ok


async def _verify_neon_tables_live() -> bool:
    import psycopg

    from scripts.migrate_postgres import (
        EXPECTED_NEON_TABLES,
        _resolve_migration_conninfo,
        _safe_host_label,
    )

    conninfo, source_name = _resolve_migration_conninfo()
    async with (
        await psycopg.AsyncConnection.connect(
            conninfo,
            autocommit=True,
            prepare_threshold=0,
            connect_timeout=15,
        ) as conn,
        conn.cursor() as cur,
    ):
        await cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector';")
        ext_row = await cur.fetchone()
        vec_ver = str(ext_row[0]) if ext_row else None

        await cur.execute(
            """
            SELECT table_name
            FROM information_schema.tables
            WHERE table_schema = 'public'
              AND table_name = ANY(%s)
            ORDER BY table_name ASC;
            """,
            (list(EXPECTED_NEON_TABLES),),
        )
        found = [str(row[0]) for row in await cur.fetchall()]

        await cur.execute("SELECT COUNT(*) FROM legal_chunks;")
        cnt_row = await cur.fetchone()
        chunk_count = int(cnt_row[0]) if cnt_row else 0

    ok = bool(vec_ver) and found == sorted(EXPECTED_NEON_TABLES) and chunk_count >= 300
    _print(
        "PASS" if ok else "FAIL",
        f"Live Neon Postgres & pgvector ({source_name} -> {_safe_host_label(conninfo)})",
        f"pgvector=v{vec_ver}, tables={found}, legal_chunks={chunk_count}",
    )
    return ok


def main() -> int:
    """Entrypoint CLI verifikasi sistem PajakAI Copilot per domain atau menyeluruh."""
    parser = argparse.ArgumentParser(
        description="Verifikasi kesiapan sistem PajakAI Copilot (offline & live)"
    )
    parser.add_argument(
        "--scope",
        nargs="+",
        choices=("all", *ALL_SCOPES),
        default=["all"],
        help="Domain pemeriksaan: all, env, data, tools, evals, api, deploy",
    )
    parser.add_argument(
        "--check-live",
        action="store_true",
        help="Sertakan uji konektivitas live ke LLM, LangSmith, Frankfurter, MCP, & Neon Postgres",
    )
    args = parser.parse_args()

    selected = list(ALL_SCOPES) if "all" in args.scope else list(dict.fromkeys(args.scope))
    runners = {
        "env": verify_environment,
        "data": verify_knowledge_base,
        "tools": verify_tools,
        "evals": verify_evals,
        "api": verify_api_and_mcp,
        "deploy": verify_deployment,
    }

    print(
        f"=== Verifikasi Sistem PajakAI Copilot (scope={','.join(selected)}, "
        f"live={args.check_live}) ===",
        flush=True,
    )
    ok = True
    for scope in selected:
        ok = runners[scope](check_live=args.check_live) and ok

    print()
    if ok:
        print("HASIL: SELURUH PEMERIKSAAN SISTEM LULUS 100%.", flush=True)
        return 0
    print("HASIL: TERDAPAT PEMERIKSAAN SISTEM YANG GAGAL.", flush=True)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
