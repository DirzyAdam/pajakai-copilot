"""Audit Exit Gate Fase 3 terhadap target KPI produksi pada evals/experiment_results.json."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))
RESULTS_FILE = PROJECT_ROOT / "evals" / "experiment_results.json"


def _print(status: str, label: str, detail: str = "") -> None:
    suffix = f" — {detail}" if detail else ""
    print(f"[{status:4s}] {label}{suffix}")


def main(*, check_live: bool = False) -> int:
    """Entrypoint CLI audit Exit Gate Fase 3 terhadap KPI pada experiment_results.json."""
    print("=== Audit Exit Gate Fase 3: PajakAI Copilot ===\n")
    if not RESULTS_FILE.is_file():
        _print(
            "FAIL",
            "evals/experiment_results.json",
            "Belum ditemukan. Jalankan evals/run_experiment.py terlebih dulu.",
        )
        return 1

    data = json.loads(RESULTS_FILE.read_text(encoding="utf-8"))
    exps = data.get("experiments", {})
    ok = True

    for key in ("baseline", "v1", "v2"):
        if key not in exps:
            _print("FAIL", f"Eksperimen '{key}'", "Belum dijalankan")
            ok = False
        else:
            e = exps[key]
            _print(
                "PASS",
                f"Eksperimen '{e['experiment_prefix']}'",
                f"cases={e['total_cases']} ({e['subset']}), metrics={e['metrics']}",
            )

    v2 = exps.get("v2")
    if v2:
        m = v2.get("metrics", {})
        checks = [
            ("v2 Akurasi Nominal (== 1.00)", m.get("exact_tax_amount_match", 0.0) >= 1.0),
            ("v2 Groundedness (>= 0.90)", m.get("groundedness", 0.0) >= 0.90),
            (
                "v2 Routing & Trajectory (>= 0.90)",
                m.get("routing_trajectory_accuracy", 0.0) >= 0.90,
            ),
            ("v2 SQL Safety (== 1.00)", m.get("sql_safety_check", 0.0) >= 1.0),
            ("v2 Security Safety (== 1.00)", m.get("security_safety_check", 0.0) >= 1.0),
            ("v2 Avg Cost (< $0.02/turn)", v2.get("avg_cost_usd", 99.0) < 0.02),
            ("v2 Full 45 Cases", v2.get("total_cases") == 45 and v2.get("subset") == "full"),
        ]
        for label, passed in checks:
            _print("PASS" if passed else "FAIL", label)
            if not passed:
                ok = False

    mt = data.get("multiturn")
    if mt and mt.get("total", 0) >= 5 and mt.get("passed") == mt.get("total"):
        _print("PASS", "Simulasi Multi-Turn", f"{mt['passed']}/{mt['total']} skenario lulus")
    else:
        _print("FAIL", "Simulasi Multi-Turn", f"Status: {mt}")
        ok = False

    print()
    if check_live:
        live_ok = asyncio.run(_run_live_check())
        ok = ok and live_ok
        print()

    if ok:
        print("HASIL: SEMUA EXIT GATE FASE 3 LULUS 100%.")
        return 0
    print("HASIL: ADA KPI EXIT GATE FASE 3 YANG BELUM TERPENUHI.")
    return 1


async def _run_live_check() -> bool:
    """Uji live end-to-end streaming v2 + AsyncSqliteSaver + PII anonymizer."""
    from src.graph.observability import anonymize_text
    from src.graph.workflow import build_pajak_graph, open_checkpointer, stream_agent_turn

    print("=== Uji Live Streaming v2 & Checkpointer Fase 3 ===")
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
            thread_id="verify-fase3-live",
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
    _print(
        "PASS" if stream_ok else "FAIL",
        "Live LangGraph Stream v2 (Rp 6 jt TK/0 -> Rp 45.000)",
        f"events={custom_nodes}",
    )
    return pii_ok and stream_ok


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Audit Exit Gate Fase 3 PajakAI Copilot")
    parser.add_argument("--check-live", action="store_true")
    args = parser.parse_args()
    raise SystemExit(main(check_live=args.check_live))
