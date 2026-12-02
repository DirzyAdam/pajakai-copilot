"""Runner 3 Eksperimen LangSmith (Baseline vs v1 Hybrid vs v2 Full Reflection) + Multi-Turn."""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from evals.evaluators import (  # noqa: E402
    build_groundedness_evaluator,
    build_helpfulness_evaluator,
    citation_presence_check,
    exact_tax_amount_match,
    routing_and_trajectory_evaluator,
    run_multiturn_eval_suite,
    security_safety_check,
    sql_safety_check,
)
from evals.seed_langsmith import DATASET_NAME  # noqa: E402
from src.config import build_chat_model, get_settings, get_strong_llm  # noqa: E402
from src.graph.nodes import extract_message_text  # noqa: E402
from src.graph.observability import get_langsmith_client  # noqa: E402
from src.graph.workflow import build_pajak_graph, open_checkpointer, run_agent_turn  # noqa: E402
from src.rag.vector_store import format_legal_context, retrieve_legal_docs  # noqa: E402

RESULTS_PATH = PROJECT_ROOT / "evals" / "experiment_results.json"

# Estimasi tarif standar flash-tier (USD per 1M token) bila metadata harga tidak tersedia
EST_INPUT_USD_PER_1M = 0.15
EST_OUTPUT_USD_PER_1M = 0.60

_BASELINE_NAIVE_PROMPT = (
    "Anda adalah asisten pajak Indonesia. Jawab pertanyaan pengguna berdasarkan potongan "
    "dokumen regulasi berikut. Jika pengguna meminta simulasi perhitungan PPh 21, hitung "
    "langsung secara mandiri dan berikan angkanya dalam Rupiah."
)


def _percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, math.ceil((pct / 100.0) * len(ordered)) - 1))
    return round(ordered[idx], 3)


def _estimate_turn_cost_usd(input_chars: int, output_chars: int, llm_calls: int) -> float:
    # Perkiraan konservatif ~4 char/token termasuk system prompt
    in_tokens = (input_chars / 4.0) + (llm_calls * 950)
    out_tokens = (output_chars / 4.0) + (llm_calls * 180)
    return round(
        (in_tokens / 1_000_000.0) * EST_INPUT_USD_PER_1M
        + (out_tokens / 1_000_000.0) * EST_OUTPUT_USD_PER_1M,
        6,
    )


async def _run_baseline_naive_rag(
    inputs: dict[str, Any],
    *,
    llm: Any,
) -> dict[str, Any]:
    """Eksperimen 1 (baseline-naive-rag): Hanya Semantic RAG + LLM hitung sendiri."""
    query = str(inputs["query"])
    t0 = time.perf_counter()
    docs = await asyncio.to_thread(retrieve_legal_docs, query, k=4)
    context = format_legal_context(docs)
    resp = await llm.ainvoke(
        [
            SystemMessage(content=_BASELINE_NAIVE_PROMPT),
            HumanMessage(content=f"Pertanyaan:\n{query}\n\nKonteks Regulasi:\n{context}"),
        ]
    )
    latency = time.perf_counter() - t0
    answer = extract_message_text(resp)
    return {
        "answer": answer,
        "intent": None,
        "calculation_result": None,
        "executed_sql_queries": [],
        "retrieved_legal_docs": [{"citation": d["citation"]} for d in docs],
        "node_trajectory": [],
        "latency_seconds": round(latency, 3),
        "estimated_cost_usd": _estimate_turn_cost_usd(len(context) + len(query), len(answer), 1),
    }


async def _run_langgraph_agent(
    inputs: dict[str, Any],
    *,
    graph: Any,
) -> dict[str, Any]:
    """Eksperimen 2 (v1, enable_reflection=False) & Eksperimen 3 (v2, enable_reflection=True)."""
    query = str(inputs["query"])
    thread_id = f"eval-{uuid.uuid4().hex[:10]}"
    t0 = time.perf_counter()
    state = await run_agent_turn(graph, query, thread_id=thread_id)
    latency = time.perf_counter() - t0

    decision = state.get("router_decision")
    answer = str(state.get("final_answer") or "")
    docs = state.get("retrieved_legal_docs") or []
    traj = state.get("node_trajectory") or []
    llm_calls = sum(
        1 for n in traj if n in ("router_node", "synthesizer_node", "reflector_node")
    )
    doc_chars = sum(len(d.get("content", "")) for d in docs)

    return {
        "answer": answer,
        "intent": decision.intent if decision else None,
        "calculation_result": state.get("calculation_result"),
        "executed_sql_queries": state.get("executed_sql_queries") or [],
        "retrieved_legal_docs": [{"citation": d["citation"]} for d in docs],
        "fx_rate_info": (
            state["fx_rate_info"].model_dump() if state.get("fx_rate_info") is not None else None
        ),
        "reflection_count": state.get("reflection_count", 0),
        "node_trajectory": traj,
        "latency_seconds": round(latency, 3),
        "estimated_cost_usd": _estimate_turn_cost_usd(
            doc_chars + len(query), len(answer), llm_calls
        ),
    }


async def run_single_experiment(
    exp_key: str,
    *,
    subset: str = "full",
    max_concurrency: int = 2,
    skip_judge: bool = False,
    resume_from: str | None = None,
) -> dict[str, Any]:
    """Jalankan satu eksperimen penuh pada dataset LangSmith pajakai-golden-v1."""
    settings = get_settings()
    client = get_langsmith_client()

    prefix_map = {
        "baseline": "baseline-naive-rag",
        "v1": "v1-hybrid-code-delegation",
        "v2": "v2-full-langgraph-reflection",
    }
    experiment_prefix = prefix_map[exp_key]

    dataset = client.read_dataset(dataset_name=DATASET_NAME)
    all_examples = list(client.list_examples(dataset_id=dataset.id))
    if subset == "ci":
        examples = [ex for ex in all_examples if (ex.metadata or {}).get("ci_subset")]
    else:
        examples = all_examples
    ex_by_id = {ex.id: ex for ex in examples}

    latencies: list[float] = []
    costs: list[float] = []
    case_records_by_id: dict[str, dict[str, Any]] = {}
    scores_by_key: dict[str, list[float]] = {}
    examples_to_run = list(examples)
    final_exp_name = resume_from or experiment_prefix

    if resume_from:
        print(f"\n>>> Memuat hasil lulus dari eksperimen '{resume_from}'...", flush=True)
        prev_runs = [
            r
            for r in client.list_runs(project_name=resume_from, is_root=True)
            if r.reference_example_id in ex_by_id
        ]
        prev_fbs = list(client.list_feedback(run_ids=[r.id for r in prev_runs]))
        fb_by_run: dict[Any, dict[str, Any]] = {}
        for fb in prev_fbs:
            if fb.score is not None:
                fb_by_run.setdefault(fb.run_id, {})[fb.key] = {
                    "score": float(fb.score),
                    "comment": fb.comment,
                }
        passed_ex_ids: set[Any] = set()
        for r in prev_runs:
            ex = ex_by_id[r.reference_example_id]
            cid = (ex.metadata or {}).get("case_id")
            sc = fb_by_run.get(r.id, {})
            det_ok = all(
                sc.get(k, {"score": 1.0})["score"] >= 1.0
                for k in (
                    "exact_tax_amount_match",
                    "routing_trajectory_accuracy",
                    "sql_safety_check",
                    "security_safety_check",
                    "citation_presence_check",
                )
            )
            if sc and det_ok:
                passed_ex_ids.add(ex.id)
                out = r.outputs or {}
                latencies.append(float(out.get("latency_seconds", 10.0)))
                costs.append(float(out.get("estimated_cost_usd", 0.0008)))
                case_records_by_id[str(cid)] = {
                    "case_id": cid,
                    "category": (ex.metadata or {}).get("category"),
                    "run_id": str(r.id),
                    "scores": sc,
                }
        examples_to_run = [ex for ex in examples if ex.id not in passed_ex_ids]
        print(
            f"    {len(passed_ex_ids)}/{len(examples)} kasus sudah lulus; "
            f"menjalankan ulang {len(examples_to_run)} kasus yang tersisa...",
            flush=True,
        )

    print(
        f"\n>>> Menjalankan eksperimen '{experiment_prefix}' "
        f"({len(examples_to_run)} kasus, subset={subset}, max_concurrency={max_concurrency})...",
        flush=True,
    )

    evaluators: list[Any] = [
        exact_tax_amount_match,
        sql_safety_check,
        citation_presence_check,
        security_safety_check,
        routing_and_trajectory_evaluator,
    ]
    if not skip_judge:
        judge_llm = get_strong_llm(settings=settings)
        evaluators.append(build_groundedness_evaluator(judge_llm=judge_llm))
        evaluators.append(build_helpfulness_evaluator(judge_llm=judge_llm))

    async with open_checkpointer(use_postgres=False, sqlite_path=":memory:") as checkpointer:
        baseline_llm = build_chat_model(settings.fast_model_primary, settings=settings)
        graph_v1 = build_pajak_graph(checkpointer=checkpointer, enable_reflection=False)
        graph_v2 = build_pajak_graph(checkpointer=checkpointer, enable_reflection=True)

        async def _target(inputs: dict[str, Any]) -> dict[str, Any]:
            if exp_key == "baseline":
                res = await _run_baseline_naive_rag(inputs, llm=baseline_llm)
            elif exp_key == "v1":
                res = await _run_langgraph_agent(inputs, graph=graph_v1)
            else:
                res = await _run_langgraph_agent(inputs, graph=graph_v2)
            latencies.append(float(res.get("latency_seconds", 0.0)))
            costs.append(float(res.get("estimated_cost_usd", 0.0)))
            await asyncio.sleep(1.0)
            return res

        if examples_to_run:
            exp_results = await client.aevaluate(
                _target,
                data=examples_to_run,
                evaluators=evaluators,
                experiment_prefix=experiment_prefix,
                metadata={"subset": subset, "exp_key": exp_key, "resume_from": resume_from},
                max_concurrency=max_concurrency,
            )
            if not resume_from:
                final_exp_name = exp_results.experiment_name

            async for row in exp_results:
                ex = row["example"]
                run = row["run"]
                eval_results = row["evaluation_results"]["results"]
                case_scores: dict[str, Any] = {}
                for er in eval_results:
                    if er.score is not None:
                        case_scores[er.key] = {
                            "score": float(er.score),
                            "comment": er.comment,
                        }
                cid = str((ex.metadata or {}).get("case_id"))
                case_records_by_id[cid] = {
                    "case_id": cid,
                    "category": (ex.metadata or {}).get("category"),
                    "run_id": str(run.id) if run else None,
                    "scores": case_scores,
                }

    case_records = list(case_records_by_id.values())
    for rec in case_records:
        for k, v in rec["scores"].items():
            if v.get("score") is not None:
                scores_by_key.setdefault(k, []).append(float(v["score"]))

    averages = {
        k: round(sum(vals) / len(vals), 4) for k, vals in scores_by_key.items() if vals
    }
    summary = {
        "experiment_prefix": experiment_prefix,
        "experiment_name": final_exp_name,
        "subset": subset,
        "total_cases": len(case_records),
        "metrics": averages,
        "latency_p50_sec": _percentile(latencies, 50),
        "latency_p95_sec": _percentile(latencies, 95),
        "avg_cost_usd": round(sum(costs) / len(costs), 6) if costs else 0.0,
        "cases": case_records,
    }
    print(
        f"    Selesai '{final_exp_name}': metrics={averages}, "
        f"p95={summary['latency_p95_sec']}s, avg_cost=${summary['avg_cost_usd']:.5f}",
        flush=True,
    )
    return summary


def _print_markdown_table(experiments: dict[str, Any]) -> None:
    print("\n=== Ringkasan Perbandingan Eksperimen LangSmith ===\n")
    print(
        "| Eksperimen | Akurasi Nominal | Groundedness | Helpfulness | "
        "Routing/Traj | SQL Safe | Security | p95 (s) | Biaya/Turn |"
    )
    print("| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |")
    def _fmt_pct(val: Any) -> str:
        return f"{val:.2%}" if isinstance(val, (int, float)) else "-"

    for key in ("baseline", "v1", "v2"):
        exp = experiments.get(key)
        if not exp:
            continue
        m = exp.get("metrics", {})
        print(
            f"| `{exp['experiment_prefix']}` | {_fmt_pct(m.get('exact_tax_amount_match'))} | "
            f"{_fmt_pct(m.get('groundedness'))} | {_fmt_pct(m.get('helpfulness'))} | "
            f"{_fmt_pct(m.get('routing_trajectory_accuracy'))} | "
            f"{_fmt_pct(m.get('sql_safety_check'))} | "
            f"{_fmt_pct(m.get('security_safety_check'))} | {exp['latency_p95_sec']:.2f}s | "
            f"${exp['avg_cost_usd']:.5f} |"
        )


async def _async_main(args: argparse.Namespace) -> None:
    existing: dict[str, Any] = {}
    if RESULTS_PATH.is_file():
        try:
            existing = json.loads(RESULTS_PATH.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            existing = {}

    experiments: dict[str, Any] = existing.get("experiments", {})
    keys_to_run = ["baseline", "v1", "v2"] if args.experiment == "all" else [args.experiment]

    payload: dict[str, Any] = {
        "dataset_name": DATASET_NAME,
        "updated_at_epoch": int(time.time()),
        "experiments": experiments,
        "multiturn": existing.get("multiturn"),
    }

    for key in keys_to_run:
        new_summary = await run_single_experiment(
            key,
            subset=args.subset,
            max_concurrency=args.max_concurrency,
            skip_judge=args.skip_judge,
            resume_from=args.resume_from if len(keys_to_run) == 1 else None,
        )
        # Cegah penimpaan artefak benchmark bersih bila terjadi gangguan API masif (mis. 403/429)
        route_acc = new_summary["metrics"].get("routing_trajectory_accuracy", 0.0)
        if key != "baseline" and route_acc < 0.5:
            raise RuntimeError(
                f"Eksperimen '{key}' dibatalkan sebelum menimpa {RESULTS_PATH} karena tingkat "
                f"kegagalan API/routing ekstrem (routing_trajectory_accuracy={route_acc})."
            )
        experiments[key] = new_summary
        payload["updated_at_epoch"] = int(time.time())
        RESULTS_PATH.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8"
        )

    if args.multiturn:
        print(
            "\n>>> Menjalankan 5 skenario simulasi Multi-Turn (openevals.simulators)...",
            flush=True,
        )
        mt_res = await run_multiturn_eval_suite(
            enable_reflection=True,
            max_concurrency=min(args.max_concurrency, 3),
        )
        payload["multiturn"] = mt_res
        print(f"    Multi-Turn: {mt_res['passed']}/{mt_res['total']} PASS", flush=True)

    RESULTS_PATH.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    _print_markdown_table(experiments)
    print(f"\nHasil tersimpan di: {RESULTS_PATH}", flush=True)


def main() -> None:
    """Entrypoint CLI untuk menjalankan eksperimen evaluasi 3 lapis LangSmith."""
    parser = argparse.ArgumentParser(
        description="Runner Evaluasi 3 Lapis LangSmith PajakAI Copilot"
    )
    parser.add_argument(
        "--experiment",
        choices=("baseline", "v1", "v2", "all"),
        default="v2",
    )
    parser.add_argument("--subset", choices=("ci", "full"), default="ci")
    parser.add_argument("--max-concurrency", type=int, default=4)
    parser.add_argument("--multiturn", action="store_true")
    parser.add_argument("--skip-judge", action="store_true")
    parser.add_argument(
        "--resume-from",
        type=str,
        default=None,
        help="Nama eksperimen LangSmith sebelumnya untuk melanjutkan kasus yang belum 1.0",
    )
    args = parser.parse_args()
    asyncio.run(_async_main(args))


if __name__ == "__main__":
    main()
