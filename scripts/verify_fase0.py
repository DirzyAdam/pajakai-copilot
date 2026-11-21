"""Skrip verifikasi otomatis Fase 0 (audit lingkungan lokal & koneksi live opsional)."""

from __future__ import annotations

import argparse
import importlib
import importlib.metadata
import sys
from pathlib import Path

from packaging.version import Version

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

REQUIRED_DIRS = [
    ".github/workflows",
    "data/raw_pdfs",
    "data/seed_csv",
    "data/faiss_index",
    "prompts",
    "src",
    "src/rag",
    "src/tools",
    "src/graph",
    "src/ui",
    "evals",
    "tests",
    "scripts",
]

REQUIRED_FILES = [
    "pyproject.toml",
    ".python-version",
    ".gitignore",
    ".env.example",
    "README.md",
    "DECISIONS.md",
    "src/__init__.py",
    "src/config.py",
]

REQUIRED_IMPORTS = [
    "langchain",
    "langchain_community",
    "langchain_text_splitters",
    "langchain_google_genai",
    "langchain_groq",
    "langgraph",
    "langgraph.checkpoint.sqlite",
    "langgraph.checkpoint.postgres",
    "psycopg",
    "psycopg_pool",
    "faiss",
    "pymupdf",
    "sqlglot",
    "sqlalchemy",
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
]

MIN_PACKAGE_VERSIONS = {
    "langgraph-checkpoint-sqlite": "3.0.1",
    "gradio": "5.32.0",
}

PLACEHOLDER_MARKERS = ("your_", "_here", "placeholder")


def _print_result(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:4s}] {label}{suffix}")


def _is_configured_secret(value: str | None) -> bool:
    if not value or not value.strip():
        return False
    lowered = value.strip().lower()
    return not any(marker in lowered for marker in PLACEHOLDER_MARKERS)


def run_local_checks() -> bool:
    """Jalankan seluruh pemeriksaan offline/lokal Fase 0."""
    print("=== Audit Lokal Fase 0: PajakAI Copilot ===\n")
    all_passed = True

    # 1. Versi Python
    py_ver = sys.version_info
    if (py_ver.major, py_ver.minor) == (3, 12):
        _print_result("PASS", "Python version", f"{py_ver.major}.{py_ver.minor}.{py_ver.micro}")
    else:
        _print_result(
            "FAIL",
            "Python version",
            f"Diharapkan 3.12.x, ditemukan {py_ver.major}.{py_ver.minor}.{py_ver.micro}",
        )
        all_passed = False

    # 2. Struktur direktori & file wajib
    missing_dirs = [d for d in REQUIRED_DIRS if not (PROJECT_ROOT / d).is_dir()]
    if not missing_dirs:
        _print_result("PASS", "Struktur direktori Bagian 2.3", f"{len(REQUIRED_DIRS)} direktori")
    else:
        _print_result("FAIL", "Struktur direktori Bagian 2.3", f"Hilang: {missing_dirs}")
        all_passed = False

    missing_files = [f for f in REQUIRED_FILES if not (PROJECT_ROOT / f).is_file()]
    if not missing_files:
        _print_result("PASS", "File fondasi Fase 0", f"{len(REQUIRED_FILES)} file")
    else:
        _print_result("FAIL", "File fondasi Fase 0", f"Hilang: {missing_files}")
        all_passed = False

    # 3. Keamanan .gitignore
    gitignore_text = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
    required_ignore_entries = [".env", ".venv", "*.db-journal", "TO_DO_LIST"]
    missing_ignores = [e for e in required_ignore_entries if e not in gitignore_text]
    if not missing_ignores:
        _print_result("PASS", "Keamanan .gitignore", "(.env, .venv, *.db-journal, TO_DO_LIST)")
    else:
        _print_result("FAIL", "Keamanan .gitignore", f"Belum tercantum: {missing_ignores}")
        all_passed = False

    # 4. Import seluruh paket inti & dev
    failed_imports: list[str] = []
    for mod in REQUIRED_IMPORTS:
        try:
            importlib.import_module(mod)
        except Exception as exc:  # noqa: BLE001
            failed_imports.append(f"{mod} ({exc})")

    if not failed_imports:
        _print_result("PASS", "Import paket inti & dev", f"{len(REQUIRED_IMPORTS)} modul")
    else:
        _print_result("FAIL", "Import paket inti & dev", "; ".join(failed_imports))
        all_passed = False

    # 5. Batas versi keamanan & fitur wajib
    for pkg_name, min_ver in MIN_PACKAGE_VERSIONS.items():
        try:
            installed = importlib.metadata.version(pkg_name)
            if Version(installed) >= Version(min_ver):
                _print_result("PASS", f"Versi {pkg_name}", f"{installed} >= {min_ver}")
            else:
                _print_result("FAIL", f"Versi {pkg_name}", f"{installed} < {min_ver}")
                all_passed = False
        except importlib.metadata.PackageNotFoundError:
            _print_result("FAIL", f"Versi {pkg_name}", "Paket tidak ditemukan")
            all_passed = False

    # 6. Sanity check src/config.py
    try:
        from src.config import get_settings, parse_model_spec

        settings = get_settings()
        fast_p = parse_model_spec(settings.fast_model_primary)
        strong_p = parse_model_spec(settings.strong_model_primary)
        _print_result(
            "PASS",
            "src/config.py",
            f"FAST={fast_p[0]}:{fast_p[1]} | STRONG={strong_p[0]}:{strong_p[1]}",
        )
    except Exception as exc:  # noqa: BLE001
        _print_result("FAIL", "src/config.py", str(exc))
        all_passed = False

    print()
    return all_passed


def run_live_checks() -> bool:
    """Uji konektivitas live ke Gemini, Groq, LangSmith, dan Neon Postgres dari .env."""
    print("=== Audit Konektivitas Live Fase 0 (.env) ===\n")
    env_file = PROJECT_ROOT / ".env"
    if not env_file.is_file():
        _print_result(
            "FAIL",
            "File .env",
            "Belum ditemukan. Salin dari .env.example terlebih dulu.",
        )
        return False

    from langsmith import Client

    from src.config import build_chat_model, get_embeddings, get_settings

    settings = get_settings()
    all_passed = True

    # 1. Google Gemini Chat & Embedding
    google_key = settings.google_api_key.get_secret_value() if settings.google_api_key else None
    if not _is_configured_secret(google_key):
        _print_result("FAIL", "GOOGLE_API_KEY", "Belum diisi nilai asli di .env")
        all_passed = False
    else:
        try:
            gemini_spec = (
                settings.fast_model_primary
                if settings.fast_model_primary.startswith("google_genai:")
                else settings.strong_model_primary
            )
            gemini_llm = build_chat_model(gemini_spec, settings=settings)
            resp = gemini_llm.invoke("Balas tepat satu kata saja: OK")
            text = (getattr(resp, "text", None) or str(resp.content)).strip().replace("\n", " ")
            _print_result("PASS", f"Gemini Chat ({gemini_spec})", f"Respons: '{text[:40]}'")
        except Exception as exc:  # noqa: BLE001
            _print_result("FAIL", "Gemini Chat", str(exc))
            all_passed = False

        try:
            embeddings = get_embeddings(settings=settings)
            vec = embeddings.embed_query("Tarif efektif rata-rata PPh 21 PP 58/2023")
            _print_result(
                "PASS",
                f"Gemini Embedding ({settings.embedding_model})",
                f"Dimensi vektor: {len(vec)}",
            )
        except Exception as exc:  # noqa: BLE001
            _print_result("FAIL", "Gemini Embedding", str(exc))
            all_passed = False

    # 2. Groq Chat
    groq_key = settings.groq_api_key.get_secret_value() if settings.groq_api_key else None
    if not _is_configured_secret(groq_key):
        _print_result("FAIL", "GROQ_API_KEY", "Belum diisi nilai asli di .env")
        all_passed = False
    else:
        try:
            groq_spec = (
                settings.strong_model_primary
                if settings.strong_model_primary.startswith("groq:")
                else settings.fast_model_fallback
            )
            groq_llm = build_chat_model(groq_spec, settings=settings)
            resp = groq_llm.invoke("Balas tepat satu kata saja: OK")
            text = (getattr(resp, "text", None) or str(resp.content)).strip().replace("\n", " ")
            _print_result("PASS", f"Groq Chat ({groq_spec})", f"Respons: '{text[:40]}'")
        except Exception as exc:  # noqa: BLE001
            _print_result("FAIL", "Groq Chat", str(exc))
            all_passed = False

    # 3. LangSmith Auth
    ls_key = settings.langsmith_api_key.get_secret_value() if settings.langsmith_api_key else None
    if not _is_configured_secret(ls_key):
        _print_result("FAIL", "LANGSMITH_API_KEY", "Belum diisi nilai asli di .env")
        all_passed = False
    else:
        try:
            client = Client(api_key=ls_key, api_url=settings.langsmith_endpoint)
            projects = list(client.list_projects(limit=1))
            _print_result(
                "PASS",
                "LangSmith API",
                f"Autentikasi berhasil ({len(projects)} proyek terdeteksi pada sampel)",
            )
        except Exception as exc:  # noqa: BLE001
            _print_result("FAIL", "LangSmith API", str(exc))
            all_passed = False

    # 4. Neon Postgres (Pooled & Direct)
    neon_targets = [
        ("Neon Postgres Pooled (DATABASE_URL)", settings.database_url),
        ("Neon Postgres Direct (DATABASE_DIRECT_URL)", settings.database_direct_url),
    ]
    for label, secret_url in neon_targets:
        db_url = secret_url.get_secret_value() if secret_url else None
        if not _is_configured_secret(db_url):
            _print_result(
                "SKIP",
                label,
                "Kosong (aman untuk dev lokal dengan SqliteSaver; wajib sebelum Fase 5)",
            )
            continue
        try:
            import psycopg

            with psycopg.connect(db_url, connect_timeout=10) as conn:
                with conn.cursor() as cur:
                    cur.execute("SELECT 1;")
                    row = cur.fetchone()
            _print_result("PASS", label, f"Koneksi aktif (SELECT 1 -> {row})")
        except Exception as exc:  # noqa: BLE001
            _print_result("FAIL", label, str(exc))
            all_passed = False

    print()
    return all_passed


def main() -> int:
    parser = argparse.ArgumentParser(description="Verifikasi kesiapan Fase 0 PajakAI Copilot")
    parser.add_argument(
        "--check-live",
        action="store_true",
        help="Uji juga konektivitas live ke Gemini, Groq, LangSmith, dan Neon Postgres dari .env",
    )
    args = parser.parse_args()

    local_ok = run_local_checks()
    live_ok = run_live_checks() if args.check_live else True

    if local_ok and live_ok:
        print("HASIL: SEMUA PEMERIKSAAN FASE 0 LULUS.")
        return 0

    print("HASIL: ADA PEMERIKSAAN YANG GAGAL. Periksa detail [FAIL] di atas.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
