"""Structured RAG Engine: Eksekutor SQLite read-only dengan validasi AST sqlglot 3 lapis."""

from __future__ import annotations

import sqlite3
import time
from pathlib import Path
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.errors import ParseError

from src.config import PROJECT_ROOT, get_settings

ALLOWED_TABLES: frozenset[str] = frozenset(
    {
        "ptkp_reference",
        "ter_rates",
        "ter_daily_rates",
        "pasal17_brackets",
        "klu_dtp_2026",
    }
)

ALLOWED_COLUMNS_BY_TABLE: dict[str, frozenset[str]] = {
    "ptkp_reference": frozenset({"kode_ptkp", "kategori_ter", "nilai_ptkp_tahunan", "deskripsi"}),
    "ter_rates": frozenset({"id", "kategori", "min_bruto", "max_bruto", "tarif_persen"}),
    "ter_daily_rates": frozenset({"id", "min_bruto", "max_bruto", "tarif_persen", "dasar_hukum"}),
    "pasal17_brackets": frozenset({"lapisan", "min_pkp", "max_pkp", "tarif_persen"}),
    "klu_dtp_2026": frozenset(
        {"kode_klu", "nama_sektor", "deskripsi_klu", "eligible_dtp", "dasar_hukum"}
    ),
}

ALL_ALLOWED_COLUMNS: frozenset[str] = frozenset().union(*ALLOWED_COLUMNS_BY_TABLE.values())

FORBIDDEN_EXPRESSION_TYPES: tuple[type[exp.Expression], ...] = (
    exp.Insert,
    exp.Update,
    exp.Delete,
    exp.Drop,
    exp.Create,
    exp.Alter,
    exp.Command,
    exp.Pragma,
    exp.Attach,
    exp.Detach,
    exp.Transaction,
    exp.Commit,
    exp.Rollback,
    exp.Union,
    exp.Intersect,
    exp.Except,
    exp.Into,
    exp.CurrentVersion,
    exp.CurrentUser,
    exp.CurrentSchema,
    exp.CurrentDatabase,
)

ALLOWED_FUNCTIONS: frozenset[str] = frozenset(
    {
        "count",
        "sum",
        "avg",
        "min",
        "max",
        "lower",
        "upper",
        "trim",
        "coalesce",
        "ifnull",
        "round",
        "abs",
        "length",
        "substr",
        "cast",
    }
)

MAX_REFERENCED_TABLES = 2
DEFAULT_MAX_LIMIT = 50
DEFAULT_QUERY_TIMEOUT_SECONDS = 2.0


class SQLSecurityError(ValueError):
    """Dilempar ketika kueri SQL melanggar kebijakan keamanan Structured RAG."""


def _resolve_db_path(db_path: Path | None = None) -> Path:
    if db_path is not None:
        return db_path.resolve()
    settings = get_settings()
    path = settings.sqlite_db_path
    return (path if path.is_absolute() else PROJECT_ROOT / path).resolve()


def validate_and_rewrite_sql(sql: str, max_limit: int = DEFAULT_MAX_LIMIT) -> str:
    """Lapis 1 & 3: Validasi AST sqlglot secara ketat dan suntikkan batas LIMIT aman."""
    if not sql or not sql.strip():
        raise SQLSecurityError("Kueri SQL tidak boleh kosong.")

    raw_sql = sql.strip()
    lowered = raw_sql.lower()

    # Cegah akses sistem SQLite atau PRAGMA sejak dini sebelum maupun saat AST parse
    if any(
        token in lowered
        for token in ("sqlite_master", "sqlite_schema", "sqlite_temp_master", "pragma")
    ):
        raise SQLSecurityError("Akses ke tabel sistem SQLite atau PRAGMA dilarang.")

    try:
        statements = [stmt for stmt in sqlglot.parse(raw_sql, read="sqlite") if stmt is not None]
    except ParseError as exc:
        raise SQLSecurityError(f"Kueri SQL gagal diparse oleh sqlglot: {exc}") from exc

    if len(statements) != 1:
        raise SQLSecurityError(
            f"Hanya tepat 1 pernyataan SELECT yang diizinkan (terdeteksi {len(statements)})."
        )

    ast = statements[0]
    if not isinstance(ast, exp.Select):
        raise SQLSecurityError(
            f"Hanya pernyataan SELECT yang diizinkan (terdeteksi: {type(ast).__name__})."
        )

    # Tolak seluruh node DDL/DML/administratif/set-op di dalam pohon AST
    for forbidden_type in FORBIDDEN_EXPRESSION_TYPES:
        if ast.find(forbidden_type) is not None:
            raise SQLSecurityError(
                f"Ekspresi SQL terlarang terdeteksi: {forbidden_type.__name__}."
            )

    # Strict Function Allowlist (menutup memory-bomb DoS seperti printf/char/zeroblob)
    # Catatan: pada sqlglot 30.x, exp.Connector (AND/OR) mewarisi exp.Func sehingga dikecualikan.
    for func_node in ast.find_all(exp.Func):
        if isinstance(func_node, exp.Connector):
            continue
        rendered_name = func_node.sql(dialect="sqlite").split("(", 1)[0].strip().lower()
        sql_name = (func_node.sql_name() or "").lower()
        raw_name = (func_node.name or "").lower()
        candidates = {n for n in (rendered_name, sql_name, raw_name) if n}
        if not (candidates & ALLOWED_FUNCTIONS):
            label = rendered_name or raw_name or sql_name or type(func_node).__name__
            raise SQLSecurityError(
                f"Fungsi SQL '{label}' tidak ada dalam allowlist fungsi yang diizinkan."
            )

    # Tolak CROSS JOIN atau comma-join implisit tanpa kondisi ON/USING (anti Cartesian DoS)
    for join_node in ast.find_all(exp.Join):
        kind = (join_node.args.get("kind") or "").upper()
        has_condition = join_node.args.get("on") is not None or bool(join_node.args.get("using"))
        if kind == "CROSS" or not has_condition:
            raise SQLSecurityError(
                "CROSS JOIN atau JOIN tanpa kondisi ON/USING dilarang untuk mencegah Cartesian DoS."
            )

    # Kumpulkan nama CTE lokal agar tidak dianggap tabel asing, tetapi tabel dalam CTE tetap dicek
    cte_names = {
        cte.alias_or_name.lower()
        for cte in ast.find_all(exp.CTE)
        if cte.alias_or_name
    }

    referenced_table_count = 0
    referenced_tables: set[str] = set()
    alias_to_table: dict[str, str] = {}
    for table_node in ast.find_all(exp.Table):
        if table_node.db:
            raise SQLSecurityError(
                f"Kualifikasi schema ('{table_node.db}.{table_node.name}') tidak diizinkan."
            )
        tname = table_node.name.lower()
        if tname in cte_names:
            continue
        if tname not in ALLOWED_TABLES:
            raise SQLSecurityError(
                f"Tabel '{table_node.name}' tidak ada dalam allowlist: {sorted(ALLOWED_TABLES)}."
            )
        referenced_table_count += 1
        referenced_tables.add(tname)
        alias_to_table[tname] = tname
        if table_node.alias:
            alias_to_table[table_node.alias.lower()] = tname

    if not referenced_tables:
        raise SQLSecurityError("Kueri SELECT harus merujuk minimal satu tabel resmi pada pajak.db.")
    if referenced_table_count > MAX_REFERENCED_TABLES:
        raise SQLSecurityError(
            f"Maksimal {MAX_REFERENCED_TABLES} referensi tabel per kueri "
            f"(terdeteksi {referenced_table_count})."
        )

    # Kumpulkan alias kolom dari klausa SELECT (diizinkan muncul di ORDER BY / GROUP BY)
    select_aliases = {
        alias.alias.lower()
        for alias in ast.find_all(exp.Alias)
        if alias.alias
    }

    # Validasi kolom terhadap allowlist
    for col_node in ast.find_all(exp.Column):
        col_name = col_node.name.lower()
        table_qualifier = col_node.table.lower() if col_node.table else ""

        if table_qualifier:
            if table_qualifier in cte_names:
                continue
            target_table = alias_to_table.get(table_qualifier)
            if not target_table:
                raise SQLSecurityError(f"Alias tabel '{col_node.table}' tidak dikenali.")
            if col_name not in ALLOWED_COLUMNS_BY_TABLE[target_table]:
                raise SQLSecurityError(
                    f"Kolom '{col_node.table}.{col_node.name}' tidak ada pada '{target_table}'."
                )
        elif col_name not in ALL_ALLOWED_COLUMNS and col_name not in select_aliases:
            raise SQLSecurityError(
                f"Kolom '{col_node.name}' tidak ada dalam allowlist kolom resmi."
            )

    # Lapis 3: Suntikkan atau batasi LIMIT <= max_limit melalui AST
    existing_limit = ast.args.get("limit")
    should_set_limit = True
    if existing_limit is not None and isinstance(existing_limit.expression, exp.Literal):
        try:
            limit_val = int(existing_limit.expression.this)
            if 1 <= limit_val <= max_limit:
                should_set_limit = False
        except (TypeError, ValueError):
            should_set_limit = True

    if should_set_limit:
        ast = ast.limit(max_limit)

    return ast.sql(dialect="sqlite")


def open_readonly_connection(
    db_path: Path | None = None,
    timeout_seconds: float = DEFAULT_QUERY_TIMEOUT_SECONDS,
) -> sqlite3.Connection:
    """Lapis 2: Buka koneksi SQLite read-only murni (mode=ro + PRAGMA query_only = ON)."""
    resolved = _resolve_db_path(db_path)
    if not resolved.is_file():
        raise FileNotFoundError(
            f"Database SQLite tidak ditemukan: {resolved}. "
            "Jalankan `python -m src.rag.build_sqlite` terlebih dulu."
        )

    uri = f"{resolved.as_uri()}?mode=ro"
    conn = sqlite3.connect(uri, uri=True, timeout=timeout_seconds, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON;")
    return conn


def execute_safe_sql(
    sql: str,
    *,
    params: tuple[Any, ...] | dict[str, Any] | None = None,
    db_path: Path | None = None,
    max_limit: int = DEFAULT_MAX_LIMIT,
    timeout_seconds: float = DEFAULT_QUERY_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    """Validasi dan eksekusi kueri SELECT pada pajak.db dengan 3 lapis keamanan."""
    safe_sql = validate_and_rewrite_sql(sql, max_limit=max_limit)
    conn = open_readonly_connection(db_path=db_path, timeout_seconds=timeout_seconds)

    deadline = time.monotonic() + timeout_seconds

    def _progress_handler() -> int:
        return 1 if time.monotonic() > deadline else 0

    conn.set_progress_handler(_progress_handler, 10_000)
    try:
        cursor = conn.execute(safe_sql, params or ())
        rows = [dict(row) for row in cursor.fetchall()]
        return {
            "executed_sql": safe_sql,
            "row_count": len(rows),
            "rows": rows,
        }
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc).lower():
            raise TimeoutError(
                f"Eksekusi kueri SQL melebihi batas waktu {timeout_seconds:.1f} detik."
            ) from exc
        raise
    finally:
        conn.set_progress_handler(None, 0)
        conn.close()


# ==============================================================================
# Helper Lookup Deterministik (untuk Code Delegation & Validasi Golden Dataset)
# ==============================================================================
def lookup_ptkp(kode_ptkp: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    """Cari kategori TER dan nilai PTKP tahunan berdasarkan kode PTKP (mis. 'TK/0', 'K/1')."""
    normalized = kode_ptkp.strip().upper()
    res = execute_safe_sql(
        """
        SELECT kode_ptkp, kategori_ter, nilai_ptkp_tahunan, deskripsi
        FROM ptkp_reference
        WHERE kode_ptkp = :kode_ptkp
        LIMIT 1
        """,
        params={"kode_ptkp": normalized},
        db_path=db_path,
    )
    return res["rows"][0] if res["rows"] else None


def lookup_ter_rate(
    kategori: str,
    penghasilan_bruto: int,
    *,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Cari lapisan dan persentase TER bulanan berdasarkan kategori (A/B/C) & bruto."""
    if penghasilan_bruto < 0:
        raise ValueError("Penghasilan bruto tidak boleh bernilai negatif.")
    res = execute_safe_sql(
        """
        SELECT id, kategori, min_bruto, max_bruto, tarif_persen
        FROM ter_rates
        WHERE kategori = :kategori
          AND :bruto BETWEEN min_bruto AND max_bruto
        LIMIT 1
        """,
        params={"kategori": kategori.strip().upper(), "bruto": int(penghasilan_bruto)},
        db_path=db_path,
    )
    return res["rows"][0] if res["rows"] else None


def lookup_ter_daily_rate(
    penghasilan_bruto_harian: int,
    *,
    db_path: Path | None = None,
) -> dict[str, Any] | None:
    """Cari lapisan dan persentase TER Harian PP 58/2023 Lampiran huruf D (<= Rp 2,5 jt)."""
    if penghasilan_bruto_harian < 0:
        raise ValueError("Penghasilan bruto harian tidak boleh bernilai negatif.")
    res = execute_safe_sql(
        """
        SELECT id, min_bruto, max_bruto, tarif_persen, dasar_hukum
        FROM ter_daily_rates
        WHERE :bruto BETWEEN min_bruto AND max_bruto
        LIMIT 1
        """,
        params={"bruto": int(penghasilan_bruto_harian)},
        db_path=db_path,
    )
    return res["rows"][0] if res["rows"] else None


def get_pasal17_brackets(*, db_path: Path | None = None) -> list[dict[str, Any]]:
    """Ambil seluruh 5 lapisan tarif progresif Pasal 17 UU HPP terurut dari lapisan 1."""
    res = execute_safe_sql(
        """
        SELECT lapisan, min_pkp, max_pkp, tarif_persen
        FROM pasal17_brackets
        ORDER BY lapisan ASC
        LIMIT 10
        """,
        db_path=db_path,
    )
    return res["rows"]


def lookup_klu_dtp(kode_klu: str, *, db_path: Path | None = None) -> dict[str, Any] | None:
    """Cek keberadaan kode KLU 5 digit pada daftar penerima insentif DTP 2026 PMK 105/2025."""
    normalized = kode_klu.strip()
    res = execute_safe_sql(
        """
        SELECT kode_klu, nama_sektor, deskripsi_klu, eligible_dtp, dasar_hukum
        FROM klu_dtp_2026
        WHERE kode_klu = :kode_klu
        LIMIT 1
        """,
        params={"kode_klu": normalized},
        db_path=db_path,
    )
    return res["rows"][0] if res["rows"] else None
