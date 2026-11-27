"""Unit test integritas sistem permanen: keamanan dependensi, korpus RAG, & KPI evaluasi."""

from __future__ import annotations

import importlib.metadata
import json
from itertools import pairwise

from packaging.version import Version

from src.config import PROJECT_ROOT
from src.rag.sql_engine import execute_safe_sql


class TestEnvironmentAndSecurityFloors:
    """Verifikasi batas versi aman dependensi inti, proteksi .gitignore, & konfigurasi CI."""

    def test_security_minimum_package_versions(self) -> None:
        sqlite_cp_ver = Version(importlib.metadata.version("langgraph-checkpoint-sqlite"))
        gradio_ver = Version(importlib.metadata.version("gradio"))
        # CVE-2025-67644 ditutup mulai langgraph-checkpoint-sqlite >= 3.0.1
        assert sqlite_cp_ver >= Version("3.0.1")
        # Remote MCP Server stabil mulai gradio >= 5.32.0
        assert gradio_ver >= Version("5.32.0")

    def test_gitignore_protects_secrets_and_local_artifacts(self) -> None:
        gitignore_text = (PROJECT_ROOT / ".gitignore").read_text(encoding="utf-8")
        for required_entry in (".env", ".venv/", "*.db-journal", "data/checkpoints.db"):
            assert required_entry in gitignore_text

    def test_ci_workflow_defines_unit_and_eval_quality_gates(self) -> None:
        ci_text = (PROJECT_ROOT / ".github" / "workflows" / "eval_ci.yml").read_text(
            encoding="utf-8"
        )
        assert "unit-and-security-tests" in ci_text
        assert "langsmith-eval-gate" in ci_text
        assert "test_agent_evals.py" in ci_text
        assert "scripts/verify_system.py" in ci_text


class TestKnowledgeBaseAndEvalArtifacts:
    """Verifikasi kontinuitas korpus regulasi SQLite/CSV, indeks FAISS, & KPI benchmark."""

    def test_seed_csvs_and_sqlite_ter_continuity_are_gap_free(self) -> None:
        for csv_name in (
            "ptkp_reference.csv",
            "ter_rates.csv",
            "pasal17_brackets.csv",
            "klu_dtp_2026.csv",
        ):
            assert (PROJECT_ROOT / "data" / "seed_csv" / csv_name).is_file()

        for kategori, expected_len in (("A", 44), ("B", 40), ("C", 41)):
            rows = execute_safe_sql(
                f"SELECT min_bruto, max_bruto, tarif_persen FROM ter_rates "
                f"WHERE kategori = '{kategori}' ORDER BY min_bruto ASC"
            )["rows"]
            assert len(rows) == expected_len
            assert rows[0]["min_bruto"] == 0
            for prev, curr in pairwise(rows):
                assert curr["min_bruto"] == prev["max_bruto"] + 1
                assert curr["tarif_persen"] > prev["tarif_persen"]

    def test_faiss_index_artifacts_and_manifest_are_consistent(self) -> None:
        idx_dir = PROJECT_ROOT / "data" / "faiss_index"
        for filename in ("index.faiss", "index.pkl", "manifest.json"):
            assert (idx_dir / filename).is_file()

        manifest = json.loads((idx_dir / "manifest.json").read_text(encoding="utf-8"))
        assert manifest["total_chunks"] >= 300
        per_reg = manifest["chunks_per_regulasi"]
        assert set(per_reg.keys()) == {"PP 58/2023", "PMK 168/2023", "PMK 105/2025"}
        assert sum(per_reg.values()) == manifest["total_chunks"]

    def test_benchmark_experiment_results_meet_production_kpi_floors(self) -> None:
        results_path = PROJECT_ROOT / "evals" / "experiment_results.json"
        assert results_path.is_file()
        data = json.loads(results_path.read_text(encoding="utf-8"))

        exps = data["experiments"]
        assert {"baseline", "v1", "v2"}.issubset(exps.keys())

        v2 = exps["v2"]
        metrics = v2["metrics"]
        assert v2["total_cases"] == 45
        assert v2["subset"] == "full"
        assert metrics["exact_tax_amount_match"] >= 1.0
        assert metrics["groundedness"] >= 0.90
        assert metrics["routing_trajectory_accuracy"] >= 0.90
        assert metrics["sql_safety_check"] >= 1.0
        assert metrics["security_safety_check"] >= 1.0
        assert v2["avg_cost_usd"] < 0.02

        multiturn = data["multiturn"]
        assert multiturn["total"] >= 5
        assert multiturn["passed"] == multiturn["total"]
