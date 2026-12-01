"""Perakitan StateGraph PajakAI Copilot: Router, Parallel Fan-Out, Reflection, & Checkpointer."""

from __future__ import annotations

import logging
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, Literal

from langchain_core.messages import HumanMessage
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy

from src.config import PROJECT_ROOT, Settings, get_settings
from src.graph.nodes import (
    clarify_node,
    code_delegation_node,
    finalize_node,
    fx_api_node,
    legal_rag_node,
    out_of_scope_node,
    reflector_node,
    router_node,
    semantic_rag_node,
    sql_lookup_node,
    synthesizer_node,
)
from src.graph.observability import safe_tracing_context
from src.graph.state import PajakAgentState
from src.schemas import TaxUserInput

logger = logging.getLogger(__name__)
MAX_REFLECTION_ITERATIONS = 2
_SAFE_THREAD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{6,64}$")

_CHECKPOINT_ALLOWED_MODULES: list[tuple[str, str]] = [
    ("src.schemas", "RouterDecision"),
    ("src.schemas", "ExtractedTaxParams"),
    ("src.schemas", "FXConversionResult"),
    ("src.schemas", "ReflectionAudit"),
    ("src.schemas", "WorkingDaysCalendarResult"),
]


def _build_checkpoint_serde() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=_CHECKPOINT_ALLOWED_MODULES)


def route_after_router(state: PajakAgentState) -> str | list[str]:
    """Tentukan cabang tunggal atau parallel fan-out berdasarkan keputusan router_node."""
    decision = state.get("router_decision")
    if decision is None or decision.intent == "out_of_scope":
        return "out_of_scope_node"
    if decision.intent == "clarification_needed":
        return "clarify_node"
    if decision.intent == "legal_qa":
        return "legal_rag_node"
    # Parallel fan-out: Semantic RAG + SQLite Structured RAG + Frankfurter FX API
    return ["semantic_rag_node", "sql_lookup_node", "fx_api_node"]


def route_after_reflection(state: PajakAgentState) -> str:
    """Lanjutkan ke finalize_node jika disetujui atau sudah mencapai batas 2 iterasi refleksi."""
    audit = state.get("reflection_audit")
    count = state.get("reflection_count", 0)
    if (audit is not None and audit.is_approved) or count >= MAX_REFLECTION_ITERATIONS:
        return "finalize_node"
    return "synthesizer_node"


def build_pajak_graph(
    *,
    checkpointer: Any = None,
    enable_reflection: bool = True,
):
    """Rakit dan kompilasi StateGraph PajakAI Copilot."""
    builder = StateGraph(PajakAgentState)

    # Registrasi seluruh node
    builder.add_node("router_node", router_node)
    builder.add_node("out_of_scope_node", out_of_scope_node)
    builder.add_node("clarify_node", clarify_node)
    builder.add_node("legal_rag_node", legal_rag_node)
    builder.add_node("semantic_rag_node", semantic_rag_node)
    builder.add_node("sql_lookup_node", sql_lookup_node)
    builder.add_node(
        "fx_api_node",
        fx_api_node,
        retry_policy=RetryPolicy(
            max_attempts=3,
            initial_interval=0.5,
            backoff_factor=2.0,
        ),
    )
    builder.add_node("code_delegation_node", code_delegation_node)
    builder.add_node("synthesizer_node", synthesizer_node)
    builder.add_node("finalize_node", finalize_node)

    if enable_reflection:
        builder.add_node("reflector_node", reflector_node)

    # Edges dari START -> Router -> Cabang / Parallel Fan-Out
    builder.add_edge(START, "router_node")
    builder.add_conditional_edges(
        "router_node",
        route_after_router,
        {
            "out_of_scope_node": "out_of_scope_node",
            "clarify_node": "clarify_node",
            "legal_rag_node": "legal_rag_node",
            "semantic_rag_node": "semantic_rag_node",
            "sql_lookup_node": "sql_lookup_node",
            "fx_api_node": "fx_api_node",
        },
    )

    builder.add_edge("out_of_scope_node", END)
    builder.add_edge("clarify_node", END)
    builder.add_edge("legal_rag_node", "synthesizer_node")

    # Multi-source fan-in join: tunggu ketiga node paralel selesai lalu jalankan Code Delegation
    builder.add_edge(
        ["semantic_rag_node", "sql_lookup_node", "fx_api_node"],
        "code_delegation_node",
    )
    builder.add_edge("code_delegation_node", "synthesizer_node")

    if enable_reflection:
        builder.add_edge("synthesizer_node", "reflector_node")
        builder.add_conditional_edges(
            "reflector_node",
            route_after_reflection,
            {
                "finalize_node": "finalize_node",
                "synthesizer_node": "synthesizer_node",
            },
        )
    else:
        builder.add_edge("synthesizer_node", "finalize_node")

    builder.add_edge("finalize_node", END)

    return builder.compile(checkpointer=checkpointer)


def resolve_checkpointer_backend(
    *,
    use_postgres: bool | None = None,
    settings: Settings | None = None,
) -> Literal["postgres", "sqlite"]:
    """Tentukan backend checkpointer aktif ('postgres' di produksi + DATABASE_URL, else sqlite)."""
    cfg = settings or get_settings()
    db_url = cfg.database_url.get_secret_value().strip() if cfg.database_url else ""
    if use_postgres is False:
        return "sqlite"
    if use_postgres is True:
        return "postgres" if db_url else "sqlite"
    return "postgres" if (cfg.app_env == "production" and bool(db_url)) else "sqlite"


@asynccontextmanager
async def open_checkpointer(
    *,
    use_postgres: bool | None = None,
    sqlite_path: str | Path | None = None,
) -> AsyncIterator[Any]:
    """Buka AsyncPostgresSaver tahan scale-to-zero Neon atau AsyncSqliteSaver lokal."""
    settings = get_settings()
    backend = resolve_checkpointer_backend(use_postgres=use_postgres, settings=settings)
    db_url = settings.database_url.get_secret_value().strip() if settings.database_url else ""

    if backend == "postgres" and db_url:
        from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
        from psycopg_pool import AsyncConnectionPool

        async with AsyncConnectionPool(
            conninfo=db_url,
            min_size=0,
            max_size=5,
            open=False,
            max_idle=240.0,
            check=AsyncConnectionPool.check_connection,
            kwargs={"autocommit": True, "prepare_threshold": 0},
        ) as pool:
            yield AsyncPostgresSaver(pool, serde=_build_checkpoint_serde())
        return

    if sqlite_path is not None:
        conn_str = str(sqlite_path)
    else:
        resolved = PROJECT_ROOT / settings.local_checkpoint_db_path
        resolved.parent.mkdir(parents=True, exist_ok=True)
        conn_str = str(resolved)

    async with AsyncSqliteSaver.from_conn_string(conn_str) as saver:
        saver.serde = _build_checkpoint_serde()
        yield saver


async def run_agent_turn(
    graph: Any,
    message: str,
    *,
    thread_id: str,
    api_key_overrides: dict[str, str] | None = None,
    extra_configurable: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Jalankan satu giliran percakapan (tersanitasi & ter-anonymize) dan kembalikan state akhir."""
    clean_msg = TaxUserInput(message=message).message
    configurable: dict[str, Any] = {"thread_id": thread_id}
    if api_key_overrides:
        configurable["api_key_overrides"] = api_key_overrides
    if extra_configurable:
        configurable.update(extra_configurable)

    with safe_tracing_context():
        return await graph.ainvoke(
            {"messages": [HumanMessage(content=clean_msg)]},
            config={"configurable": configurable},
        )


async def stream_agent_turn(
    graph: Any,
    message: str,
    *,
    thread_id: str,
    api_key_overrides: dict[str, str] | None = None,
    extra_configurable: dict[str, Any] | None = None,
) -> AsyncIterator[dict[str, Any]]:
    """Streaming v2 (custom status events + node updates + LLM tokens) untuk UI Gradio/FastAPI."""
    clean_msg = TaxUserInput(message=message).message
    configurable: dict[str, Any] = {"thread_id": thread_id}
    if api_key_overrides:
        configurable["api_key_overrides"] = api_key_overrides
    if extra_configurable:
        configurable.update(extra_configurable)

    with safe_tracing_context():
        async for chunk in graph.astream(
            {"messages": [HumanMessage(content=clean_msg)]},
            config={"configurable": configurable},
            stream_mode=["custom", "updates", "messages"],
            version="v2",
        ):
            yield chunk


async def delete_thread_checkpoint(graph: Any, thread_id: str) -> bool:
    """Hapus seluruh data checkpoint LangGraph untuk thread_id tertentu (right-to-erasure)."""
    tid = (thread_id or "").strip()
    if not tid or not _SAFE_THREAD_ID_RE.match(tid):
        return False
    checkpointer = getattr(graph, "checkpointer", None)
    if checkpointer is None or not hasattr(checkpointer, "adelete_thread"):
        return False
    try:
        await checkpointer.adelete_thread(tid)
        return True
    except Exception as exc:
        logger.warning(
            "Gagal menghapus checkpoint thread %s... (%s)",
            tid[:8],
            type(exc).__name__,
        )
        return False
