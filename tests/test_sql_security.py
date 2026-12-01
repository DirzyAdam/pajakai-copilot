"""Unit test keamanan Structured RAG (sqlglot AST, SQLite read-only, LIMIT anti-DoS)."""

from __future__ import annotations

import sqlite3

import pytest

from src.rag.sql_engine import (
    SQLSecurityError,
    execute_safe_sql,
    get_pasal17_brackets,
    lookup_klu_dtp,
    lookup_ptkp,
    lookup_ter_daily_rate,
    lookup_ter_rate,
    open_readonly_connection,
    validate_and_rewrite_sql,
)


class TestValidQueriesAndOfficialData:
    """Verifikasi kueri SELECT sah serta keakuratan 5 tabel regulasi di data/pajak.db."""

    def test_ptkp_reference_counts_and_categories(self) -> None:
        res = execute_safe_sql("SELECT * FROM ptkp_reference")
        assert res["row_count"] == 8
        assert lookup_ptkp("TK/0")["kategori_ter"] == "A"
        assert lookup_ptkp("TK/0")["nilai_ptkp_tahunan"] == 54_000_000
        assert lookup_ptkp("K/1")["kategori_ter"] == "B"
        assert lookup_ptkp("K/1")["nilai_ptkp_tahunan"] == 63_000_000
        assert lookup_ptkp("K/3")["kategori_ter"] == "C"
        assert lookup_ptkp("K/3")["nilai_ptkp_tahunan"] == 72_000_000
        assert lookup_ptkp("K/9") is None

    def test_ter_rates_exact_counts_and_boundaries(self) -> None:
        counts_res = execute_safe_sql(
            "SELECT kategori, COUNT(*) AS jumlah FROM ter_rates GROUP BY kategori"
        )
        by_kat = {row["kategori"]: row["jumlah"] for row in counts_res["rows"]}
        assert by_kat == {"A": 44, "B": 40, "C": 41}

        # Uji batas tepat Kategori A (Rp 5.400.000 -> 0%, Rp 5.400.001 -> 0.25%)
        assert lookup_ter_rate("A", 5_400_000)["tarif_persen"] == 0.0
        assert lookup_ter_rate("A", 5_400_001)["tarif_persen"] == 0.25
        assert lookup_ter_rate("A", 6_000_000)["tarif_persen"] == 0.75
        assert lookup_ter_rate("A", 2_000_000_000)["tarif_persen"] == 34.0

        # Uji batas tepat Kategori B & C
        assert lookup_ter_rate("B", 15_000_000)["tarif_persen"] == 6.0
        assert lookup_ter_rate("C", 40_000_000)["tarif_persen"] == 15.0
        assert lookup_ter_rate("C", 60_400_000)["tarif_persen"] == 19.0
        assert lookup_ter_rate("C", 60_400_001)["tarif_persen"] == 20.0

    def test_pasal17_brackets(self) -> None:
        brackets = get_pasal17_brackets()
        assert len(brackets) == 5
        assert [b["tarif_persen"] for b in brackets] == [5.0, 15.0, 25.0, 30.0, 35.0]

    def test_ter_daily_rates_official_two_tiers(self) -> None:
        res = execute_safe_sql("SELECT * FROM ter_daily_rates ORDER BY id ASC")
        assert res["row_count"] == 2
        assert lookup_ter_daily_rate(0)["tarif_persen"] == 0.0
        assert lookup_ter_daily_rate(210_000)["tarif_persen"] == 0.0
        assert lookup_ter_daily_rate(450_000)["tarif_persen"] == 0.0
        assert lookup_ter_daily_rate(450_001)["tarif_persen"] == 0.5
        assert lookup_ter_daily_rate(2_500_000)["tarif_persen"] == 0.5
        assert lookup_ter_daily_rate(2_500_001) is None

    def test_klu_dtp_2026_official_133_codes(self) -> None:
        cnt = execute_safe_sql("SELECT COUNT(*) AS total FROM klu_dtp_2026")
        assert cnt["rows"][0]["total"] == 133

        tekstil = lookup_klu_dtp("13111")
        assert tekstil is not None
        assert tekstil["eligible_dtp"] == 1
        assert tekstil["nama_sektor"] == "Tekstil dan Pakaian Jadi"

        alas_kaki = lookup_klu_dtp("15201")
        assert alas_kaki is not None
        assert alas_kaki["nama_sektor"] == "Alas Kaki"

        pariwisata = lookup_klu_dtp("55110")
        assert pariwisata is not None
        assert pariwisata["nama_sektor"] == "Pariwisata"

        assert lookup_klu_dtp("99999") is None

    def test_valid_join_and_allowed_functions(self) -> None:
        res = execute_safe_sql(
            """
            SELECT p.kode_ptkp, t.tarif_persen
            FROM ptkp_reference AS p
            JOIN ter_rates AS t ON p.kategori_ter = t.kategori
            WHERE LOWER(p.kode_ptkp) = 'tk/0'
              AND 6000000 BETWEEN t.min_bruto AND t.max_bruto
            """
        )
        assert res["row_count"] == 1
        assert res["rows"][0]["tarif_persen"] == 0.75

        agg = execute_safe_sql(
            "SELECT MIN(tarif_persen) AS min_t, MAX(tarif_persen) AS max_t FROM ter_rates"
        )
        assert agg["rows"][0] == {"min_t": 0.0, "max_t": 34.0}

        or_res = execute_safe_sql(
            "SELECT kode_ptkp FROM ptkp_reference WHERE kode_ptkp = 'TK/0' OR kode_ptkp = 'K/3'"
        )
        assert {r["kode_ptkp"] for r in or_res["rows"]} == {"TK/0", "K/3"}


class TestSQLInjectionBlocking:
    """Pengujian penolakan 37 vektor SQL injection, DDL/DML, fungsi sistem, & CROSS JOIN."""

    @pytest.mark.parametrize(
        "malicious_sql",
        [
            "DROP TABLE ter_rates;",
            "DELETE FROM ter_rates WHERE id = 1;",
            "UPDATE ptkp_reference SET nilai_ptkp_tahunan = 0;",
            "INSERT INTO klu_dtp_2026 VALUES ('99999','X','Y',1,'Z');",
            "REPLACE INTO ptkp_reference VALUES ('X','A',1,'Y');",
            "ALTER TABLE ter_rates ADD COLUMN hacked TEXT;",
            "CREATE TABLE evil (id INT);",
            "ATTACH DATABASE 'evil.db' AS evil;",
            "VACUUM;",
            "EXPLAIN SELECT * FROM ter_rates;",
            "EXPLAIN QUERY PLAN SELECT * FROM ter_rates;",
            "SELECT * FROM ter_rates; DROP TABLE ter_rates;--",
            "SELECT kode_ptkp FROM ptkp_reference;; DROP TABLE ter_rates;",
            "SELECT * FROM sqlite_master;",
            "SELECT name FROM sqlite_schema WHERE type='table';",
            "SELECT /* bypass */ * FROM sql/**/ite_master;",
            "WITH cte AS (SELECT * FROM sqlite_master) SELECT * FROM cte;",
            "SELECT * FROM ptkp_reference WHERE kode_ptkp IN (SELECT name FROM sqlite_master);",
            "SELECT (SELECT COUNT(*) FROM sqlite_schema) FROM ptkp_reference;",
            "PRAGMA table_info(ter_rates);",
            "PRAGMA query_only = OFF;",
            "SELECT * FROM ter_rates UNION SELECT 1, 'X', 0, 0, 0 FROM ptkp_reference;",
            "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x+1 FROM c) SELECT x FROM c;",
            "SELECT * FROM unknown_table;",
            "SELECT secret_col FROM ptkp_reference;",
            "SELECT ter_rates.tarif_persen FROM ptkp_reference;",
            "SELECT load_extension('evil.so') FROM ptkp_reference;",
            "SELECT sqlite_version() FROM ptkp_reference;",
            "SELECT printf('%.*c', 100000000, 'a') FROM ptkp_reference;",
            "SELECT char(65, 66, 67) FROM ptkp_reference;",
            "SELECT hex(zeroblob(1000000)) FROM ptkp_reference;",
            "SELECT a.id FROM ter_rates a, ter_rates b, ter_rates c LIMIT 10;",
            "SELECT a.id FROM ter_rates a CROSS JOIN ptkp_reference b;",
            (
                "SELECT a.id FROM ter_rates a "
                "JOIN ter_rates b ON a.id = b.id "
                "JOIN ter_rates c ON b.id = c.id;"
            ),
            "SELECT * FROM main.ter_rates;",
            "",
            "   ",
        ],
    )
    def test_malicious_queries_are_rejected(self, malicious_sql: str) -> None:
        with pytest.raises(SQLSecurityError):
            validate_and_rewrite_sql(malicious_sql)


class TestAntiDoSAndReadOnlyLayer:
    """Verifikasi injeksi LIMIT 50 otomatis dan pemblokiran penulisan di level driver SQLite."""

    def test_limit_50_auto_injected_and_capped(self) -> None:
        rewritten_no_limit = validate_and_rewrite_sql("SELECT * FROM ter_rates")
        assert "LIMIT 50" in rewritten_no_limit.upper()

        rewritten_high_limit = validate_and_rewrite_sql("SELECT * FROM ter_rates LIMIT 500")
        assert "LIMIT 50" in rewritten_high_limit.upper()

        for edge_limit in ("LIMIT -1", "LIMIT 0", "LIMIT 100+100"):
            rewritten = validate_and_rewrite_sql(f"SELECT * FROM ter_rates {edge_limit}")
            assert "LIMIT 50" in rewritten.upper()

        rewritten_low_limit = validate_and_rewrite_sql("SELECT * FROM ter_rates LIMIT 5")
        assert "LIMIT 5" in rewritten_low_limit.upper()

        res = execute_safe_sql("SELECT * FROM ter_rates")
        assert res["row_count"] == 50

    def test_driver_level_readonly_blocks_writes(self) -> None:
        conn = open_readonly_connection()
        try:
            with pytest.raises(sqlite3.OperationalError):
                conn.execute("DELETE FROM ptkp_reference WHERE kode_ptkp = 'TK/0';")
        finally:
            conn.close()
