"""Unit test integritas sistem permanen: keamanan dependensi, korpus RAG, & KPI evaluasi."""

from __future__ import annotations

import csv
import importlib.metadata
import json
import sqlite3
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
    """Verifikasi kontinuitas korpus regulasi SQLite/CSV, legal_chunks.json, & KPI benchmark."""

    def test_seed_csvs_and_sqlite_ter_continuity_are_gap_free(self) -> None:
        for csv_name in (
            "ptkp_reference.csv",
            "ter_rates.csv",
            "ter_daily_rates.csv",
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

        daily_rows = execute_safe_sql(
            "SELECT min_bruto, max_bruto, tarif_persen FROM ter_daily_rates ORDER BY min_bruto ASC"
        )["rows"]
        assert len(daily_rows) == 2
        assert daily_rows[0]["min_bruto"] == 0
        assert daily_rows[0]["max_bruto"] == 450_000
        assert daily_rows[1]["min_bruto"] == 450_001
        assert daily_rows[1]["max_bruto"] == 2_500_000

    def test_legal_chunks_json_corpus_is_consistent_and_zero_pickle(self) -> None:
        chunks_file = PROJECT_ROOT / "data" / "legal_chunks.json"
        assert chunks_file.is_file()
        assert not (PROJECT_ROOT / "data" / "faiss_index").exists()

        payload = json.loads(chunks_file.read_text(encoding="utf-8"))
        assert payload["total_chunks"] >= 300
        assert payload["embedding_dimensions"] == 768
        assert payload.get("fts_normalizer") == "pysastrawi_indonesian_v1"
        per_reg = payload["chunks_per_regulasi"]
        assert set(per_reg.keys()) == {"PP 58/2023", "PMK 168/2023", "PMK 105/2025"}
        assert sum(per_reg.values()) == payload["total_chunks"]
        chunks = payload["chunks"]
        assert len(chunks) == payload["total_chunks"]
        assert all(str(ch.get("fts_tokens", "")).strip() for ch in chunks)

    def test_pajak_db_contains_only_five_official_tables_and_matches_csvs(self) -> None:
        db_path = PROJECT_ROOT / "data" / "pajak.db"
        conn = sqlite3.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        try:
            objects = conn.execute(
                "SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%'"
            ).fetchall()
        finally:
            conn.close()

        tables = {name for obj_type, name in objects if obj_type == "table"}
        forbidden_types = {obj_type for obj_type, _ in objects if obj_type in ("trigger", "view")}
        assert tables == {
            "ptkp_reference",
            "ter_rates",
            "ter_daily_rates",
            "pasal17_brackets",
            "klu_dtp_2026",
        }
        assert not forbidden_types

        csv_dir = PROJECT_ROOT / "data" / "seed_csv"
        for table_name in sorted(tables):
            with (csv_dir / f"{table_name}.csv").open(encoding="utf-8", newline="") as f:
                csv_count = sum(1 for _ in csv.DictReader(f))
            db_count = int(
                execute_safe_sql(f"SELECT COUNT(*) AS n FROM {table_name}")["rows"][0]["n"]
            )
            assert db_count == csv_count

    def test_benchmark_experiment_results_meet_production_kpi_floors(self) -> None:
        results_path = PROJECT_ROOT / "evals" / "experiment_results.json"
        assert results_path.is_file()
        data = json.loads(results_path.read_text(encoding="utf-8"))

        exps = data["experiments"]
        assert {"baseline", "v1", "v2"}.issubset(exps.keys())

        v2 = exps["v2"]
        metrics = v2["metrics"]
        assert v2["total_cases"] == 58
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
